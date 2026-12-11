import { openClic as showClic } from './workspace-clic.js';
import { edgesExplorer } from './workspace-edges.js';
import { pathwaysSetup, pathwaysResults } from './workspace-pathways.js';

const root = document.documentElement;
const view = document.querySelector('#view');
const projectSelect = document.querySelector('#project');
const projectLabel = document.querySelector('label[for="project"]');
let projectSearch;
const hubReference = document.querySelector('#hub-reference');
const message = document.querySelector('#message');
const nav = document.querySelector('.rail');
const projectActions = document.querySelector('.project-actions');
const moreProjectActions = document.querySelector('#more-project-actions');
const secondaryProjectActions = document.querySelector('#secondary-project-actions');
const contentLayout = document.querySelector('.content-layout');
const modelPane = document.querySelector('#model-pane');
const modelPaneBody = document.querySelector('#model-pane-body');
const modelPaneTabs = modelPane.querySelector('nav');
const modelPaneFullView = document.querySelector('#model-pane-full-view');
const outputsPane = document.querySelector('#outputs-pane');
const outputsPaneBody = document.querySelector('#outputs-pane-body');
const paneLayoutKey = 'activity-hub-pane-layout';
const minimumPaneWidth = 136;
const maximumPaneWidth = 560;
const paneDefaults = {
  model: { width: 260, collapsed: false, narrowOpen: false },
  outputs: { width: 300, collapsed: false, open: false },
};
const panes = {
  model: { element: modelPane, label: 'Activity Browser pane', direction: 1 },
  outputs: { element: outputsPane, label: 'Project outputs pane', direction: -1 },
};
let paneLayout = readPaneLayout();
const openViewBar = document.querySelector('#open-views');
const compactViewLayout = matchMedia('(max-width: 900px)');
const themeButton = document.querySelector('#theme');
const releaseNotice = document.querySelector('#release-notice');

const launchKey = location.hash.slice(1);
if (launchKey) {
  sessionStorage.setItem('activity-hub-key', launchKey);
  history.replaceState(null, '', location.pathname + location.search);
}
const token = sessionStorage.getItem('activity-hub-key');
const tab = crypto.randomUUID();
const projectChannel = new BroadcastChannel('activity-hub-project');
const releaseChannel = new BroadcastChannel('activity-hub-updates');
const drafts = new Set();
let draftRequest = Promise.resolve();
let project;
let currentView = 'overview';
let pendingProjectView;
let viewSequence = 0;
let suggestionSequence = 0;
let calculation;
const openViews = new Map();
const openViewGroups = new Map();
const groupedViewNames = new Map([['Activity', 'Activity Details'], ['Results', 'LCA Results']]);
const modelingViews = new Set(['activity-browser', 'databases', 'search', 'categories', 'parameters',
  'setups', 'results', 'database-manager', 'ecoinvent', 'impact-files']);
const startupPages = new Map([
  ['Welcome', ['overview', 'Overview']],
  ['Parameters', ['parameters', 'Parameters']],
  ['Settings', ['settings', 'Settings']],
]);
const calculations = new Map();
let visibleOpenView;
let lastModelingView;
let modelPaneSequence = 0;
let modelPaneProject;
let outputsPaneSequence = 0;
const resultPanels = new WeakMap();
let resultTabLayout;
const monteCarloViews = new WeakMap();
const sensitivityViews = new WeakMap();
const traversalViews = new Map();
const traversalRuns = new Map();
const workspaceViews = new Map();
const sampleViews = new Map();
const activeAnalysisRuns = new WeakSet();
let preferences = { startup: {}, appearance: {}, metadatastore: {} };
let updateNoticeDismissed = false;

function node(tag, className, content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (content !== undefined) element.append(content);
  return element;
}

function setHubReference(label, setup, sample = false) {
  hubReference.hidden = !label;
  hubReference.textContent = label ? `Reference flow · ${label}${sample ? ' (sample)' : ''}` : '';
  hubReference.title = setup || '';
}

function setTheme(theme) {
  root.dataset.theme = theme;
  themeButton.textContent = theme === 'dark' ? 'Light theme' : 'Dark theme';
}
setTheme(localStorage.getItem('activity-hub-theme') ||
  (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
themeButton.addEventListener('click', () => {
  const theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
  localStorage.setItem('activity-hub-theme', theme);
  setTheme(theme);
});

if (document.fullscreenEnabled) {
  const fullScreen = document.querySelector('#full-screen');
  fullScreen.hidden = false;
  document.addEventListener('fullscreenchange', () => {
    fullScreen.textContent = document.fullscreenElement ? 'Exit full screen' : 'Full screen';
  });
  fullScreen.addEventListener('click', async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await root.requestFullscreen();
    } catch {
      showMessage('Your browser could not change full-screen mode.', true);
    }
  });
}

async function request(path, payload, keepalive = false) {
  const headers = { Authorization: `Bearer ${token || ''}` };
  const options = { headers, keepalive };
  if (payload !== undefined) {
    options.method = 'POST';
    headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(payload);
  }
  const response = await fetch(`/api/${path}`, options);
  return readResponse(response);
}

async function readResponse(response) {
  const data = await response.json();
  if (!response.ok) {
    throw Object.assign(new Error(data.error || 'Activity Hub could not complete this action.'), { code: data.code, data });
  }
  return data;
}

function projectContext(state = project) {
  return { project: state.project, revision: state.revision };
}

function warnBeforeUnload(event) {
  event.preventDefault();
  event.returnValue = '';
}

function sendDraft(context, dirty) {
  draftRequest = draftRequest.catch(() => {}).then(() => request('project/draft', { ...context, tab, dirty }));
  draftRequest.catch(error => {
    if (error.code === 'project-changed') syncProject();
    else showMessage(error.message, true);
  });
}

function setDraft(activity, id, dirty) {
  const wasDirty = drafts.size > 0;
  if (dirty) drafts.add(id);
  else drafts.delete(id);
  const isDirty = drafts.size > 0;
  if (wasDirty === isDirty) return;
  if (isDirty) window.addEventListener('beforeunload', warnBeforeUnload);
  else window.removeEventListener('beforeunload', warnBeforeUnload);
  sendDraft(projectContext(activity), isDirty);
}

function clearDraft() {
  drafts.clear();
  window.removeEventListener('beforeunload', warnBeforeUnload);
}

function trackEditorDraft(editor) {
  editor.dataset.editDraft = '';
  return editor;
}

function setEditorDraft(control, dirty = true) {
  const editor = control?.closest('[data-edit-draft]');
  if (editor && project) setDraft(project, editor, dirty);
}

for (const event of ['input', 'change']) {
  contentLayout.addEventListener(event, ({ target }) => {
    if (target.matches('input:not([type="search"]), textarea, select')) setEditorDraft(target);
  });
}

new MutationObserver(() => {
  if (resultTabLayout && !resultTabLayout.strip.isConnected) releaseResultTabLayout();
  if (!project) return;
  for (const draft of drafts) {
    if (draft instanceof HTMLElement && !draft.isConnected) setDraft(project, draft, false);
  }
}).observe(contentLayout, { childList: true, subtree: true });

function canLeaveView() {
  const pending = [...drafts].filter(draft => !(draft instanceof HTMLElement) || view.contains(draft));
  if (pending.length) {
    const message = pending.some(draft => draft instanceof HTMLElement) ? 'Discard unsaved edits?' :
      currentView === 'parameters' ? 'Discard unsaved flow edits?' : 'Leave this Activity and discard unsaved flow edits?';
    if (!window.confirm(message)) return false;
  }
  for (const draft of pending) setDraft(project, draft, false);
  return true;
}

function showMessage(text, error = false) {
  message.textContent = text || '';
  message.hidden = !text;
  message.dataset.error = String(error);
}

function table(columns, rows, groups = []) {
  const grid = node('table', 'data-table');
  const header = grid.createTHead().insertRow();
  for (const column of columns) {
    const cell = node('th', '', column);
    cell.scope = 'col';
    header.append(cell);
  }
  const body = grid.createTBody();
  let group;
  for (const [index, values] of rows.entries()) {
    if (groups[index] && groups[index] !== group) {
      group = groups[index];
      const label = node('th', 'row-group', group);
      label.scope = 'rowgroup';
      label.colSpan = columns.length;
      body.insertRow().append(label);
    }
    const row = body.insertRow();
    for (const value of values) {
      row.insertCell().append(value ?? '');
    }
  }
  return node('div', 'table-scroll', grid);
}

function panel(title, content, action) {
  const header = node('div', 'panel-title', node('h2', '', title));
  if (action) header.append(action);
  const section = node('section', 'panel', header);
  section.append(...(Array.isArray(content) ? content : [content]));
  return section;
}

function tableBatchActions(...actions) {
  const count = node('span', 'muted');
  count.setAttribute('role', 'status');
  const element = node('div', 'table-batch-actions', count);
  element.append(...actions);
  element.hidden = true;
  return { element, update(selected) {
    element.hidden = !selected;
    count.textContent = selected ? `${selected} selected` : '';
  } };
}

function button(label, action, className = 'quiet-button') {
  const control = node('button', className, label);
  control.type = 'button';
  control.addEventListener('click', action);
  return control;
}

function actionGroup(label, actions, accessibleLabel = label) {
  const group = node('div', 'action-group');
  const popup = contextActions(group, accessibleLabel);
  const trigger = button(label, event => {
    if (popup.menu.matches(':popover-open')) popup.dismiss();
    else popup.show(trigger, event, actions, true);
  });
  trigger.setAttribute('aria-label', accessibleLabel);
  trigger.setAttribute('aria-haspopup', 'dialog');
  trigger.setAttribute('aria-expanded', 'false');
  trigger.addEventListener('pointerdown', event => {
    if (popup.menu.matches(':popover-open')) event.preventDefault();
  });
  popup.menu.addEventListener('toggle', () => {
    trigger.setAttribute('aria-expanded', String(popup.menu.matches(':popover-open')));
  });
  group.append(trigger, popup.menu);
  return group;
}

function optionDisclosure(label, ...content) {
  const summary = node('summary', '', label);
  summary.setAttribute('aria-label', label);
  const details = node('details', 'option-disclosure', summary);
  details.append(...content);
  bindDisclosureEscape(details, summary);
  details.addEventListener('invalid', event => {
    if (details.open) return;
    details.open = true;
    const field = event.target;
    const firstInvalid = [...(field.form?.elements || [field])].find(control => control.willValidate && !control.validity.valid);
    if (field === firstInvalid) requestAnimationFrame(() => field.focus());
  }, true);
  return details;
}

function describeOptions(details, description) {
  const summary = details.querySelector('summary');
  let state = summary.querySelector('.control-state');
  if (!state) {
    state = node('span', 'control-state');
    state.setAttribute('aria-hidden', 'true');
    summary.append(state);
  }
  state.textContent = description;
  if (description) summary.setAttribute('aria-description', description);
  else summary.removeAttribute('aria-description');
}

function bindDisclosureEscape(details, summary = details.querySelector('summary')) {
  details.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !details.open || event.defaultPrevented) return;
    event.preventDefault();
    details.open = false;
    summary.focus();
  });
}

function taskForms(label, tasks, initial) {
  const navigation = node('nav', 'task-choices');
  navigation.setAttribute('aria-label', label);
  const controls = tasks.map(([name], index) => button(name, () => select(index)));
  function select(index) {
    tasks.forEach(([, panel], current) => {
      panel.hidden = current !== index;
      controls[current].setAttribute('aria-pressed', String(current === index));
    });
  }
  navigation.append(...controls);
  select(initial);
  return [navigation, ...tasks.map(([, panel]) => panel)];
}

function frameCloseButton(action) {
  const close = button('×', action, 'quiet-button frame-close');
  close.setAttribute('aria-label', 'Close');
  close.title = 'Close';
  return close;
}

function viewMoveKeys(strip) {
  return strip?.dataset.axis === 'vertical' ? ['ArrowUp', 'ArrowDown'] : ['ArrowLeft', 'ArrowRight'];
}

function setViewMoveShortcuts(control, strip) {
  control.setAttribute('aria-keyshortcuts', viewMoveKeys(strip).map(key => `Alt+${key}`).join(' '));
}

function makeViewMovable(item, control, id, strip) {
  item.dataset.movableView = id;
  control.dataset.viewMoveHandle = '';
  setViewMoveShortcuts(control, strip);
}

function enableViewReordering(strip, saveOrder) {
  let drag;
  let marker;
  let suppressClick = false;
  const itemFor = target => target.closest('[data-movable-view]');
  const handleFor = target => {
    const handle = target.closest('button[data-view-move-handle]');
    return handle && itemFor(handle)?.parentElement === strip ? handle : null;
  };
  const clearMarker = () => {
    marker?.removeAttribute('data-drop-side');
    marker = undefined;
  };
  const isAfter = (event, item) => {
    const bounds = item.getBoundingClientRect();
    return strip.dataset.axis === 'vertical'
      ? event.clientY > bounds.top + bounds.height / 2
      : event.clientX > bounds.left + bounds.width / 2;
  };
  const move = (item, target, after) => {
    const focused = item.contains(document.activeElement) ? document.activeElement : null;
    if (after) target.after(item);
    else target.before(item);
    focused?.focus();
    saveOrder?.(Array.from(strip.children, entry => entry.dataset.movableView));
  };
  const targetAt = event => {
    const element = document.elementFromPoint(event.clientX, event.clientY);
    const target = element && itemFor(element);
    return target?.parentElement === strip && target !== drag.item ? target : null;
  };
  strip.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0 || event.pointerType === 'touch') return;
    const handle = handleFor(event.target);
    if (!handle) return;
    drag = { item: itemFor(handle), id: event.pointerId, x: event.clientX, y: event.clientY, active: false };
    handle.setPointerCapture(event.pointerId);
  });
  strip.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    if (!drag.active && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 6) return;
    drag.active = true;
    clearMarker();
    marker = targetAt(event);
    if (marker) marker.dataset.dropSide = isAfter(event, marker) ? 'after' : 'before';
  });
  strip.addEventListener('pointerup', event => {
    if (drag?.id !== event.pointerId || !drag.active) return;
    suppressClick = true;
    const target = targetAt(event);
    clearMarker();
    if (target) move(drag.item, target, isAfter(event, target));
    setTimeout(() => { suppressClick = false; }, 0);
  });
  strip.addEventListener('lostpointercapture', event => {
    if (drag?.id !== event.pointerId) return;
    drag = undefined;
    clearMarker();
  });
  strip.addEventListener('click', event => {
    if (!suppressClick || event.detail === 0) return;
    event.preventDefault();
    event.stopPropagation();
  }, true);
  strip.addEventListener('keydown', event => {
    if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || !handleFor(event.target)) return;
    const [previous, next] = viewMoveKeys(strip);
    if (event.key !== previous && event.key !== next) return;
    event.preventDefault();
    const item = itemFor(event.target);
    const after = event.key === next;
    const target = after ? item.nextElementSibling : item.previousElementSibling;
    if (!target) return;
    move(item, target, after);
    const label = event.target.getAttribute('aria-label') || event.target.textContent;
    const position = [...strip.children].indexOf(item) + 1;
    showMessage(`${label} moved to position ${position} of ${strip.children.length}.`);
  });
}

enableViewReordering(openViewBar);

function openViewKey(kind, id) {
  return JSON.stringify([kind, id]);
}

function openActivities(entries) {
  const activities = new Map(entries);
  if (!activities.size || !canLeaveView()) return;
  for (const [id, label] of activities) {
    if (!openViews.has(openViewKey('Activity', id))) {
      rememberOpenView('Activity', id, label, () => openActivity(id), 'databases', false);
    }
  }
  selectInventoryActivity(activities.keys().next().value);
}

function selectInventoryActivity(id) {
  const key = openViewKey('Activity', id);
  if (visibleOpenView === key) return;
  const entry = openViews.get(key);
  return entry ? entry.reopen() : openActivity(id);
}

async function openActivitySelection(context, activities) {
  const sequence = viewSequence;
  try {
    const result = await request('activity/manage', { ...context, operation: 'open-selected', activities });
    if (sequence === viewSequence) openActivities(result.activities);
  } catch (error) { showMessage(error.message, true); }
}

function selectOpenView(key) {
  openViews.get(visibleOpenView)?.control.removeAttribute('aria-current');
  visibleOpenView = key;
  const current = openViews.get(key);
  for (const group of openViewGroups.values()) group.control.removeAttribute('aria-current');
  if (!current) {
    syncModelPane();
    return;
  }
  if (modelingViews.has(currentView) && current.kind !== 'Page') lastModelingView = key;
  syncModelPane();
  current.control.setAttribute('aria-current', 'page');
  if (current.group) {
    current.group.selected = key;
    current.group.control.setAttribute('aria-current', 'page');
  }
  revealSelectedOpenView();
}

function revealSelectedOpenView() {
  const current = openViews.get(visibleOpenView);
  if (!current) return;
  if (current.group) revealOpenView(current.group.items, current.element);
  revealOpenView(openViewBar, current.group?.element || current.element);
}

function revealOpenView(strip, item) {
  const frame = strip.getBoundingClientRect();
  const card = item.getBoundingClientRect();
  if (strip.dataset.axis === 'vertical') {
    if (card.bottom > frame.bottom) strip.scrollTop += card.bottom - frame.bottom;
    else if (card.top < frame.top) strip.scrollTop -= frame.top - card.top;
  } else if (card.right > frame.right) strip.scrollLeft += card.right - frame.right;
  else if (card.left < frame.left) strip.scrollLeft -= frame.left - card.left;
}

function openViewGroup(kind) {
  const label = groupedViewNames.get(kind);
  if (!label) return null;
  if (openViewGroups.has(kind)) return openViewGroups.get(kind);
  const items = node('div', 'open-view-group-items');
  items.dataset.axis = openViewBar.dataset.axis;
  const control = button(label, () => {
    const entry = openViews.get(group.selected) || [...openViews.values()].find(item => item.group === group);
    if (entry && !entry.control.hasAttribute('aria-current') && canLeaveView()) entry.reopen();
  }, 'open-view-group-title');
  control.setAttribute('aria-label', `Open ${label} group`);
  const element = node('section', 'open-view-group', control);
  element.setAttribute('aria-label', label);
  element.setAttribute('role', 'group');
  element.append(items);
  const group = { control, element, items };
  makeViewMovable(element, control, kind, openViewBar);
  enableViewReordering(items);
  openViewGroups.set(kind, group);
  openViewBar.append(element);
  return group;
}

function rememberOpenView(kind, id, label, reopen, fallback, activate = true) {
  const key = openViewKey(kind, id);
  let entry = openViews.get(key);
  if (!entry) {
    const group = openViewGroup(kind);
    const strip = group?.items || openViewBar;
    const control = button(label, () => {
      if (visibleOpenView !== key && canLeaveView()) entry.reopen();
    }, '');
    const close = button('×', () => {
      const current = visibleOpenView === key;
      if (current && !canLeaveView()) return;
      const sibling = current && group ? element.nextElementSibling || element.previousElementSibling : null;
      const next = sibling && openViews.get(sibling.dataset.movableView);
      forgetOpenView(kind, id);
      if (next) next.reopen();
      else if (current) navigate(fallback);
      const active = next?.control || openViews.get(visibleOpenView)?.control || openViewBar.querySelector('button') || nav.querySelector('[aria-current]');
      active?.focus();
    }, '');
    const element = node('span', 'open-view', control);
    element.append(close);
    makeViewMovable(element, control, key, strip);
    entry = { kind, control, close, element, group };
    openViews.set(key, entry);
    strip.append(element);
    openViewBar.hidden = false;
  }
  entry.reopen = reopen;
  entry.control.replaceChildren(node('span', 'open-view-kind', kind), label);
  entry.control.title = `${kind}: ${label}`;
  entry.control.setAttribute('aria-label', `${kind}: ${label}`);
  entry.close.setAttribute('aria-label', `Close ${kind.toLowerCase()}: ${label}`);
  if (activate) selectOpenView(key);
}

function forgetOpenView(kind, id) {
  const key = openViewKey(kind, id);
  const entry = openViews.get(key);
  entry?.element.remove();
  if (entry?.group && !entry.group.items.childElementCount) {
    entry.group.element.remove();
    openViewGroups.delete(kind);
  }
  openViews.delete(key);
  openViewBar.hidden = !openViews.size;
  if (visibleOpenView === key) selectOpenView();
  if (kind === 'Results') {
    calculations.delete(id);
    if (calculation?.job === id) calculation = [...calculations.values()].at(-1);
  }
}

function clearOpenViews() {
  releaseResultTabLayout();
  selectOpenView();
  lastModelingView = undefined;
  openViews.clear();
  openViewGroups.clear();
  calculations.clear();
  calculation = undefined;
  openViewBar.replaceChildren();
  openViewBar.hidden = true;
}

function restoreStartupPages() {
  for (const name of new Set(preferences.startup.shown_pages)) {
    const page = startupPages.get(name);
    if (!page) continue;
    const [viewName, label] = page;
    rememberOpenView('Page', viewName, label, () => navigate(viewName), 'overview', false);
  }
}

function databasePanel(compact, open = openDatabase) {
  const databases = compact ? project.databases.slice(0, 6) : project.databases;
  if (!databases.length) return panel('Databases', node('p', 'empty', 'This Project has no databases.'));
  const selection = new Set();
  const formatter = new Intl.NumberFormat();
  const dateFormatter = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  const rows = databases.map(db => {
    const name = node('span', 'inventory-activity-name', button(db.name, () => open(db.name), 'text-button'));
    if (db.readOnly) name.append(activityIcon('locked', 'Read-only'));
    const cells = [name, db.backend, db.readOnly ? 'Read-only' : 'Writable'];
    if (compact) return cells;
    const select = node('input');
    select.type = 'checkbox';
    select.setAttribute('aria-label', `Select database ${db.name}`);
    select.addEventListener('change', () => {
      if (select.checked) selection.add(db.name);
      else selection.delete(db.name);
      updateActions();
    });
    const modified = new Date(db.modified ?? NaN);
    let time = '—';
    if (Number.isFinite(modified.getTime())) {
      time = node('time', '', dateFormatter.format(modified));
      time.dateTime = db.modified;
    }
    return [select, ...cells, Number.isFinite(db.activities) ? formatter.format(db.activities) : '—',
      db.dependencies.join(', ') || '—', db.defaultAllocation || '—', time];
  });
  if (compact) return panel('Databases', table(['Name', 'Backend', 'Access'], rows),
    button('View databases', () => navigate('databases')));

  const context = projectContext();
  const selected = () => databases.filter(db => selection.has(db.name));
  const exportSelected = button('Export selected databases', () => navigate('database-manager', {
    exportDatabases: selected().map(db => db.name),
  }));
  let deleting = false;
  const remove = button('Delete selected databases', async () => {
    if (!canLeaveView()) return;
    const chosen = selected();
    const names = chosen.map(db => db.name);
    const summary = names.slice(0, 8);
    if (names.length > summary.length) summary.push(`…and ${names.length - summary.length} more`);
    const count = chosen.every(db => Number.isFinite(db.activities)) ? chosen.reduce((sum, db) => sum + db.activities, 0) : null;
    const records = count == null ? '' : ` (${formatter.format(count)} ${count === 1 ? 'record' : 'records'})`;
    if (!window.confirm(`Delete ${names.length} ${names.length === 1 ? 'database' : 'databases'}${records} and references to their Activities?\n\n${summary.join('\n')}`)) return;
    deleting = true;
    updateActions();
    try {
      const state = await request('database/manage', { ...context, operation: 'delete-many', names, confirmed: true });
      if (context.project !== project.project || context.revision !== project.revision) return;
      updateAfterProjectAction(state, `Deleted ${names.length} ${names.length === 1 ? 'database' : 'databases'}.`);
    } catch (error) { showMessage(error.message, true); }
    finally { deleting = false; updateActions(); }
  });
  remove.classList.add('danger-button');
  const actions = tableBatchActions(exportSelected, remove);
  const updateActions = () => {
    exportSelected.disabled = remove.disabled = deleting || !selection.size;
    actions.update(selection.size);
  };
  updateActions();
  const headings = ['Select', 'Name', 'Backend', 'Access', 'Records', 'Dependencies', 'Default allocation', 'Last modified'];
  const contents = table(headings, rows);
  contents.classList.add('database-table');
  contents.tabIndex = 0;
  contents.setAttribute('role', 'region');
  contents.setAttribute('aria-label', 'Database list');
  contents.addEventListener('keydown', event => {
    if (event.key !== 'Delete' || event.repeat || event.ctrlKey || event.metaKey
        || event.altKey || event.shiftKey || remove.disabled) return;
    event.preventDefault();
    remove.click();
  });
  const gridRows = [...contents.querySelectorAll('tr')];
  for (const row of gridRows) row.cells[headings.indexOf('Records')].classList.add('numeric');
  const columns = node('div', 'metadata-column-options');
  const options = optionDisclosure('Table options', columns);
  const essential = new Set(['Select', 'Name', 'Access', 'Records']);
  for (const [index, label] of headings.entries()) {
    if (essential.has(label)) continue;
    const [field, choice] = settingCheckbox(label, false);
    const setColumn = () => {
      for (const row of gridRows) row.cells[index].hidden = !choice.checked;
    };
    choice.addEventListener('change', setColumn);
    setColumn();
    columns.append(field);
  }
  columns.addEventListener('change', () => describeOptions(options, columns.querySelector('input:checked') ? 'Custom columns' : ''));
  return panel('Databases', [options, actions.element, contents]);
}

function setupPreview() {
  const { setups, setupVersions } = project;
  const rows = setups.slice(0, 6).map(name => [button(name, () => openSetup(name), 'text-button'),
    button('Run', event => runSetup(name, event.currentTarget, setupVersions[name]))]);
  const contents = rows.length ? table(['Name', 'Calculate'], rows) : node('p', 'empty', 'This Project has no calculation setups.');
  return panel('Calculation setups', contents, rows.length ? button('View setups', () => navigate('setups')) : null);
}

function savedSetups(title, sequence, target = view) {
  const { setups: names, setupCounts, setupVersions } = project;
  const context = projectContext();
  const controls = new Map();
  const formatter = new Intl.NumberFormat();
  const rows = names.map(name => {
    const select = node('input');
    select.type = 'checkbox';
    select.setAttribute('aria-label', `Select setup ${name}`);
    select.addEventListener('change', () => updateActions());
    controls.set(name, select);
    const { referenceFlows, impactCategories } = setupCounts[name];
    return [select, button(name, () => openSetup(name), 'text-button'), formatter.format(referenceFlows),
      formatter.format(impactCategories), button('Run', event => runSetup(name, event.currentTarget, setupVersions[name]))];
  });
  const contents = rows.length ? table(['Select', 'Name', 'Reference flows', 'Impact categories', 'Calculate'], rows) :
    node('p', 'empty', 'This Project has no calculation setups.');
  const dropZone = node('div', 'setup-drop-zone', contents);
  dropZone.append(node('p', 'flow-drop-hint', 'Drop products here to create a setup.'));
  enableSetupCreateDrop(dropZone, draft => showDroppedSetup(title, draft));
  const sources = setupDragSources('inv', context, true);
  if (!rows.length) return panel('Saved setups', [sources, dropZone]);
  const selectAll = node('input');
  selectAll.type = 'checkbox';
  selectAll.setAttribute('aria-label', 'Select all setups');
  selectAll.addEventListener('change', () => {
    for (const control of controls.values()) control.checked = selectAll.checked;
    updateActions();
  });
  contents.querySelector('th').replaceChildren(selectAll);
  contents.classList.add('saved-setup-table');
  const selected = () => names.filter(name => controls.get(name).checked);
  const open = button('Open selected setups', () => {
    if (!canLeaveView()) return;
    const chosen = selected();
    for (const name of chosen) {
      if (!openViews.has(openViewKey('Setup', name))) rememberOpenView('Setup', name, name, () => openSetup(name), 'setups');
    }
    if (chosen.length) openSetup(chosen[0]);
  });
  let deleting = false;
  const remove = button('Delete selected setups', async () => {
    deleting = true;
    updateActions();
    try {
      const review = await request('calculation/setup', { ...context, operation: 'delete-many-review', names: selected() });
      if (!currentBrowserView(target, sequence)) return;
      if (!window.confirm(`Delete ${review.names.length} ${review.names.length === 1 ? 'calculation setup' : 'calculation setups'}?\n\n${review.names.join('\n')}`)) return;
      const result = await request('calculation/setup', {
        ...context, operation: 'delete-many', names: review.names, confirmed: true, reviewed: review.version,
      });
      if (context.project !== project?.project || context.revision !== project.revision) return;
      for (const name of result.names) forgetOpenView('Setup', name);
      projectChannel.postMessage(context.revision);
      if (currentBrowserView(target, sequence)) {
        await openSetupList(nextBrowserView(target), target);
        showMessage(`Deleted ${result.deleted} ${result.deleted === 1 ? 'calculation setup' : 'calculation setups'}.`);
      } else syncProject();
    } catch (error) { if (currentBrowserView(target, sequence)) showMessage(error.message, true); }
    finally { deleting = false; updateActions(); }
  });
  remove.classList.add('danger-button');
  const actions = tableBatchActions(open, remove);
  const updateActions = () => {
    const count = selected().length;
    selectAll.checked = count === names.length;
    selectAll.indeterminate = count > 0 && count < names.length;
    selectAll.disabled = deleting;
    for (const control of controls.values()) control.disabled = deleting;
    open.disabled = remove.disabled = deleting || !count;
    open.setAttribute('aria-label', count ? `Open selected setups (${count})` : 'Open selected setups');
    actions.update(count);
  };
  updateActions();
  return panel('Saved setups', [sources, actions.element, dropZone]);
}

async function openSetupList(sequence, target = view) {
  const title = heading('Calculation setups', project.project);
  title.append(button('New setup', () => revealActivityEditor(setupNameForm(), title), 'primary-button'));
  target.replaceChildren(title);
  target.setAttribute('aria-busy', 'true');
  try {
    const state = await request('project');
    if (!currentBrowserView(target, sequence)) return;
    if (state.revision !== project.revision) return setProject(state);
    forgetRemovedProjectViews(state);
    project = state;
    target.append(savedSetups(title, sequence, target));
  } catch (error) { if (currentBrowserView(target, sequence)) showMessage(error.message, true); }
  finally { if (currentBrowserView(target, sequence)) target.setAttribute('aria-busy', 'false'); }
}

function overview(modeling = false) {
  const banner = node('header', 'overview-banner', node('p', '', modeling ? project.project : 'Project overview'));
  banner.append(node('h1', '', modeling ? 'Activity Browser' : project.project));
  if (project.publishingInventory) {
    banner.append(node('p', '', 'Publishing an inventory to this Project.'),
      button('View Jobs', () => navigate('jobs')));
  }
  const stats = node('dl', 'stats');
  for (const [label, count] of [
    ['Databases', project.databases.length],
    ['Calculation setups', project.setups.length],
    ['Impact categories', project.impactCategories],
  ]) {
    const stat = node('div', 'stat', node('dt', '', label));
    stat.append(node('dd', '', count.toLocaleString()));
    stats.append(stat);
  }
  if (modeling) return [banner, stats];
  const panels = node('div', 'overview-panels');
  const shown = preferences.startup.shown_panes;
  if (!shown || shown.includes('Databases')) panels.append(databasePanel(true));
  if (!shown || shown.includes('Calculation Setups')) panels.append(setupPreview());
  if (!shown || shown.includes('Impact Categories')) {
    panels.append(panel('Impact categories', categorySearchForm('', search => navigate('categories', { search }))));
  }
  return [banner, stats, panels];
}

function openActivityBrowser() {
  const previous = openViews.get(lastModelingView);
  if (previous && canLeaveView()) return previous.reopen();
  if (!previous) navigate('activity-browser');
}

function navigate(name, options = {}) {
  if (name === 'outputs') return showProjectOutputs();
  if (!canLeaveView()) return;
  viewSequence += 1;
  currentView = name;
  if (!project) return;
  view.scrollTo(0, 0);
  const address = ['activity-browser', 'workspaces'].includes(name) ? `?view=${name}` : location.pathname;
  history.replaceState(null, '', address);
  markNavigation(name);
  const pageKey = openViewKey('Page', name);
  if (openViews.has(pageKey)) selectOpenView(pageKey);
  if (name === 'help') return openHelp(viewSequence);
  if (name === 'settings') return openSettings(viewSequence);
  if (name === 'metadata') return openMetadataStore(viewSequence);
  if (name === 'categories') return openCategories(viewSequence, options.search);
  if (name === 'parameters') return openParameters(viewSequence);
  if (name === 'workspaces') return openWorkspaces(viewSequence);
  if (name === 'search') return openDatabase(null);
  if (name === 'setups') return openSetupList(viewSequence);
  if (name === 'jobs') {
    view.replaceChildren(heading('Jobs'));
    return refreshJobs(viewSequence);
  }
  if (name === 'project-restore') return options.job ? openProjectRestore(options.job, viewSequence) : navigate('jobs');
  const pages = {
    overview,
    'activity-browser': () => overview(true),
    databases: () => {
      const title = heading('Project databases', project.project);
      title.append(button('Manage databases', () => navigate('database-manager'), 'primary-button'));
      return [title, databasePanel(false)];
    },
    'database-manager': () => databaseManager(options.exportDatabases, options.importDraft),
    ecoinvent: ecoinventView,
    'impact-files': () => impactFileView(options.categories, options.releaseReview),
    results: resultView,
    projects: projectManager,
  };
  view.replaceChildren(...pages[name]());
  if (name === 'database-manager' && options.exportDatabases?.length) view.querySelector('[data-inventory-export] select')?.focus();
  if (name === 'database-manager' && options.importDraft) view.querySelector('[data-inventory-import] input:not([type=file])')?.focus();
  view.setAttribute('aria-busy', 'false');
  document.title = `${project.project} · Activity Hub`;
}

async function openSetup(name) {
  if (!canLeaveView()) return;
  const sequence = ++viewSequence;
  currentView = 'setups';
  markNavigation('setups');
  const title = heading(name, 'Calculation setup', { label: 'Calculation setups', action: () => navigate('setups') });
  title.classList.add('setup-heading');
  view.replaceChildren(title);
  view.setAttribute('aria-busy', 'true');
  try {
    const setup = await request(`calculation/setup?${new URLSearchParams({ name })}`);
    if (sequence !== viewSequence) return;
    history.replaceState(null, '', `?${new URLSearchParams({ setup: name, project: project.project })}`);
    rememberOpenView('Setup', name, name, () => openSetup(name), 'setups');
    const context = { ...projectContext(), name, version: setup.version };
    project.setupVersions = { ...project.setupVersions, [name]: setup.version };
    let saving = false;
    const apply = async (values, control) => {
      if (saving || sequence !== viewSequence) return;
      saving = true;
      if (control) control.disabled = true;
      try {
        await request('calculation/setup', { ...context, ...values });
        setEditorDraft(control, false);
        if (sequence !== viewSequence) return;
        if (values.operation === 'delete') {
          forgetOpenView('Setup', name);
          projectChannel.postMessage(context.revision);
          navigate('setups');
        } else await openSetup(name);
      } catch (error) { showMessage(error.message, true); }
      finally {
        saving = false;
        if (control) control.disabled = false;
      }
    };
    const state = openViews.get(openViewKey('Setup', name));
    const mode = node('select');
    mode.append(new Option('Standard', 'standard'), new Option('Scenario', 'scenario'));
    mode.value = state.calculationMode ?? 'standard';
    const run = node('div', 'setup-run');
    run.append(settingsField('Calculation mode', mode),
      button('Run calculation', event => runSetup(name, event.currentTarget, context.version, mode.value), 'primary-button'));
    const actions = node('div', 'row-actions');
    actions.append(actionGroup('Send to', [
      button('Open in edges', () => openEdges(name, { version: context.version })),
      button('Open in TRAILS', () => openPackage('TRAILS', { setup: name })),
    ]), actionGroup('Setup actions', [
      button('Rename', () => revealActivityEditor(setupNameForm(context, 'rename'), title)),
      button('Duplicate', () => revealActivityEditor(setupNameForm(context, 'duplicate'), title)),
      button('Delete', event => {
        if (window.confirm(`Delete calculation setup “${name}”?`)) apply({ operation: 'delete', confirmed: true }, event.currentTarget);
      }, 'quiet-button danger-button'),
    ]));
    title.append(run, actions);
    const entryActions = (entry, row, index, entryIndex) => {
      if (!entry.id || !(entry.product || entry.name)) return [];
      const reference = [[entry.amount, entry.unit].filter(Boolean).join(' '), entry.product || entry.name, entry.location]
        .filter(Boolean).join(' · ');
      const actions = [button('Set as Hub reference flow', () => setHubReference(reference, name))];
      if (row.active) actions.push(button('Open flow in TRAILS', async event => {
        const control = event.currentTarget;
        control.disabled = true;
        try {
          const captured = await request('workspace/trails/reference', {
            ...context, setup: name, row: index, entry: entryIndex,
          });
          if (sequence === viewSequence) openPackage('TRAILS', { reference: captured });
        } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
        finally { control.disabled = false; }
      }));
      return actions;
    };
    const rowActions = (kind, rows, row, index, showDemand) => {
      const up = button('Move up', event => apply({ operation: 'move', kind, row: index, destinationRow: index - 1 }, event.currentTarget));
      const down = button('Move down', event => apply({ operation: 'move', kind, row: index, destinationRow: index + 1 }, event.currentTarget));
      up.disabled = index === 0;
      down.disabled = index === rows.length - 1;
      const actions = [
        button('Edit', () => revealActivityEditor(kind === 'inv' ? setupDemandForm(apply, row, index) : setupCategoryForm(apply, row, index), title)),
        up, down, button('Remove', event => apply({ operation: 'remove', kind, row: index }, event.currentTarget), 'quiet-button danger-button'),
      ];
      if (kind === 'inv' && row.active) {
        actions.push(button('Open row in edges', () => openEdges(name, { version: context.version, rows: [index] })));
      }
      if (kind === 'inv' && row.entries.length === 1) {
        const [entry] = row.entries;
        if (!showDemand && entry.id) actions.push(button('Open Activity', () => openActivity(entry.id)));
        actions.push(...entryActions(entry, row, index, 0));
      }
      const subject = kind === 'inv' ? 'reference flow' : 'impact category';
      return node('div', 'row-actions', actionGroup('⋯', actions, `Actions for ${subject} ${index + 1}`));
    };
    const active = (kind, index, row) => {
      const checkbox = node('input', 'setup-included');
      checkbox.type = 'checkbox';
      checkbox.checked = row.active;
      checkbox.setAttribute('aria-label', `Include ${kind === 'inv' ? 'reference flow' : 'impact category'} ${index + 1}`);
      checkbox.addEventListener('change', () => apply({ operation: 'enable', kind, row: index, active: checkbox.checked }, checkbox));
      return checkbox;
    };
    const demandEntries = (row, index) => {
      const entries = node('ul', 'demand-entries');
      for (const [entryIndex, entry] of row.entries.entries()) {
        const item = node('li');
        const label = [entry.product || entry.name, entry.location, entry.database, entry.type === 'waste' ? 'Waste' : ''].filter(Boolean).join(' · ');
        item.append(entry.id ? button(label, () => openActivity(entry.id), 'text-button') : node('span', 'muted', label),
          node('span', 'numeric', `${entry.amount} ${entry.unit}`));
        const actions = row.entries.length > 1 ? entryActions(entry, row, index, entryIndex) : [];
        if (actions.length) item.append(actionGroup('⋯', actions, `Flow actions for ${label}, entry ${entryIndex + 1}`));
        entries.append(item);
      }
      return entries;
    };
    for (const [kind, label, model, columns, hidden, add] of [
      ['inv', 'Reference flows', setup.demands,
        [['demand', 'Demand'], ['product', 'Product'], ['process', 'Process'], ['amount', 'Amount'],
          ['unit', 'Unit'], ['database', 'Database'], ['location', 'Location']],
        ['product', 'process', 'amount', 'unit', 'database', 'location'],
        button('Add reference flow', () => revealActivityEditor(setupDemandForm(apply), title))],
      ['ia', 'Impact categories', setup.categories,
        [['category', 'Category'], ['unit', 'Unit'], ['factorCount', 'Factors']], ['factorCount'],
        button('Add category', () => revealActivityEditor(setupCategoryForm(apply), title))],
    ]) {
      const target = node('div', 'setup-drop-zone');
      const selection = setupRowSelection(kind, model, context, apply, () => sequence === viewSequence);
      const summary = kind === 'inv' ? 'Reference flow table options' : 'Impact category table options';
      const controls = localTableOptions(columns, {
        title: summary, filterLabel: kind === 'inv' ? 'Filter reference flow column' : 'Filter impact category column',
        groupLabel: kind === 'inv' ? 'Group reference flows by' : 'Group impact categories by',
      }, render, { hidden, state: (state.setupTables ||= {})[kind] ||= {} });
      const records = model.map((row, index) => {
        const entries = kind === 'inv' ? row.entries.map(entry => {
          const product = entry.product || entry.name;
          return { ...entry, product, demand: [product, entry.process, entry.location, entry.database, entry.amount, entry.unit]
            .filter(value => value !== '' && value != null).join(' · ') };
        }) : [{ ...row, category: row.name.join(' › ') }];
        return { row, index, entries };
      });
      const hint = node('p', 'flow-drop-hint', kind === 'inv' ? 'Drop products or wastes here.' : 'Drop impact categories here.');
      target.append(selection.actions, hint);
      let grid;

      function render() {
        grid?.remove();
        if (!records.length) return;
        const visible = controls.visibleColumns();
        const group = controls.group();
        const visibleRecords = controls.filterRows(records, record => record.entries);
        if (group) {
          for (const record of visibleRecords) {
            const labels = [...new Set(record.entries.map(entry => entry[group]).filter(value => value !== '' && value != null))];
            record.groupValue = labels.length === 1 ? labels[0] : labels.join(' + ');
          }
        }
        const ordered = group ? controls.groupRows(visibleRecords, 'groupValue') : visibleRecords;
        const showDemand = visible.some(([key]) => key === 'demand');
        const rows = ordered.map(({ row, index, entries }) => {
          const actions = rowActions(kind, model, row, index, showDemand);
          if (kind === 'inv' && !showDemand && entries.length > 1) {
            const details = node('details', '', node('summary', '', 'Flow actions'));
            details.append(demandEntries(row, index));
            actions.append(details);
          }
          const cells = visible.map(([field]) => {
            if (field === 'demand') return demandEntries(row, index);
            if (field === 'category') return button(entries[0].category, () => openCategory(row.name), 'text-button');
            if (entries.length === 1) return entries[0][field] ?? '';
            const values = node('ul', 'setup-column-values');
            values.append(...entries.map(entry => node('li', '', entry[field] ?? '—')));
            return values;
          });
          return { index, cells: [active(kind, index, row), ...cells, actions] };
        });
        grid = rows.length ? setupReorderTable(['Included', ...visible.map(([, heading]) => heading), 'Actions'],
          rows, kind, apply, () => saving, selection) : node('p', 'empty', 'No setup rows match these filters.');
        if (group && rows.length) controls.addGroups(grid, ordered, kind, 'groupValue');
        hint.before(grid);
      }

      render();
      enableSetupAddDrop(target, context, kind, apply, () => saving);
      const section = panel(label, [setupDragSources(kind, context), ...(records.length ? [controls.details] : []), target], add);
      section.setAttribute('aria-label', label);
      view.append(section);
    }
    const scenarios = node('div');
    view.append(scenarios);
    const showScenarios = () => {
      state.calculationMode = mode.value;
      scenarios.hidden = mode.value !== 'scenario';
      if (!scenarios.hidden && !scenarios.childElementCount) scenarios.append(scenarioPanel(context, state));
    };
    mode.addEventListener('change', showScenarios);
    showScenarios();
  } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
  finally { if (sequence === viewSequence) view.setAttribute('aria-busy', 'false'); }
}

function setupDragSources(kind, context, productsOnly = false) {
  const demands = kind === 'inv';
  const details = node('details', 'inventory-column-options');
  details.append(node('summary', '', productsOnly ? 'Find products to drag' :
    demands ? 'Find reference flows to drag' : 'Find impact categories to drag'));
  const form = node('form', 'project-form');
  const query = node('input');
  query.type = 'search';
  const submit = node('button', 'quiet-button', productsOnly ? 'Find products' :
    demands ? 'Find products and wastes' : 'Find impact categories');
  submit.type = 'submit';
  const results = node('div', 'flow-providers');
  form.append(settingsField(productsOnly ? 'Product search' : demands ? 'Product or waste search' : 'Impact category search', query), submit);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      if (demands) {
        const listing = productsOnly ? 'setup-products' : 'products';
        const { activities, total } = await request(`activities?${new URLSearchParams({ kind: listing, q: query.value })}`);
        const labels = activityOptions(activities, 'products');
        results.replaceChildren(...dragChoiceRows(activities, (_, index) => labels[index].text,
          (source, selected) => productsOnly ? enableProviderPointerDrag(source, context, selected, '[data-setup-create-drop]') :
            makeProviderDraggable(source, context, selected)));
        if (total > activities.length) results.append(node('p', 'muted', `Showing ${activities.length} of ${total} matches. Refine your search to find more.`));
      } else {
        const { categories } = await request(`impact-categories?${new URLSearchParams({ q: query.value })}`);
        results.replaceChildren(...dragChoiceRows(categories, item => [item.name.join(' › '), item.unit].filter(Boolean).join(' · '),
          (source, selected) => makeCategoryDraggable(source, context, selected)));
      }
      if (!results.childElementCount) results.append(node('p', 'muted', 'No matches.'));
    } catch (error) { if (details.isConnected) showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  details.append(form, results);
  return details;
}

function enableSetupAddDrop(target, context, kind, apply, busy) {
  const mime = kind === 'inv' ? providerDragType : categoryDragType;
  const accepts = transfer => transfer.types.includes(mime) && (kind === 'ia' ||
    !transfer.types.some(type => type === providerDragInputOnly || type === providerDragOutputOnly));
  target.addEventListener('dragover', event => {
    if (busy() || !accepts(event.dataTransfer)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    target.classList.add('drop-active');
  });
  target.addEventListener('dragleave', event => {
    if (!target.contains(event.relatedTarget)) target.classList.remove('drop-active');
  });
  target.addEventListener('drop', event => {
    target.classList.remove('drop-active');
    if (!accepts(event.dataTransfer)) return;
    event.preventDefault();
    if (busy()) return;
    try {
      const { project, revision, providers, categories } = JSON.parse(event.dataTransfer.getData(mime));
      if (project !== context.project || revision !== context.revision) throw new Error('Choose items from the current Project.');
      apply({ operation: 'add-many', kind, selection: kind === 'inv' ? providers : categories });
    } catch (error) { showMessage(error.message, true); }
  });
}

function enableSetupCreateDrop(target, openDraft) {
  target.dataset.setupCreateDrop = '';
  const receive = ({ project: source, revision, providers }) => {
    if (!project || source !== project.project || revision !== project.revision) throw new Error('Choose items from the current Project.');
    if (!Array.isArray(providers) || !providers.length) throw new Error('Drop one or more products to create a calculation setup.');
    openDraft({ project: source, revision, providers });
  };
  target.addEventListener('provider-drop', event => {
    try { receive(event.detail); }
    catch (error) { showMessage(error.message, true); }
  });
  target.addEventListener('dragover', event => {
    if (!event.dataTransfer.types.includes(setupProductsDragType)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    target.classList.add('drop-active');
  });
  target.addEventListener('dragleave', event => {
    if (!target.contains(event.relatedTarget)) target.classList.remove('drop-active');
  });
  target.addEventListener('drop', event => {
    target.classList.remove('drop-active');
    if (!event.dataTransfer.types.includes(setupProductsDragType)) return;
    event.preventDefault();
    try {
      receive(JSON.parse(event.dataTransfer.getData(setupProductsDragType)));
    } catch (error) { showMessage(error.message, true); }
  });
}

function scrollRegionAtEdge(region, x, y) {
  const { left, right, top, bottom } = region.getBoundingClientRect();
  if (x < left || x > right || y < top || y > bottom) return false;
  const edge = 48;
  const distanceFromTop = y - top;
  const distanceFromBottom = bottom - y;
  const distance = Math.min(distanceFromTop, distanceFromBottom);
  if (distance >= edge) return false;
  const before = region.scrollTop;
  const step = Math.ceil((edge - distance) / 3);
  region.scrollTop += distanceFromTop < distanceFromBottom ? -step : step;
  return region.scrollTop !== before;
}

function scrollFlowDropAtEdge(target, x, y) {
  const table = target?.querySelector('.flow-table');
  return Boolean(table && scrollRegionAtEdge(table, x, y)) || scrollRegionAtEdge(view, x, y);
}

function enableProviderPointerDrag(source, context, providers, destinationSelector, {
  accepts = () => true, autoScroll = false,
  highlight = (destination, active) => destination.classList.toggle('drop-active', active),
} = {}) {
  let drag;
  let target;
  let scrollFrame;
  let suppressClick = false;
  const clearTarget = () => {
    if (target) highlight(target, false);
    target = undefined;
  };
  const targetAt = event => {
    const destination = document.elementFromPoint(event.clientX, event.clientY)?.closest(destinationSelector);
    return destination && accepts(destination, drag.items) ? destination : undefined;
  };
  const highlightTarget = position => {
    const destination = targetAt(position);
    if (destination === target) return;
    clearTarget();
    target = destination;
    if (target) highlight(target, true, drag.items);
  };
  const scrollAtEdge = () => {
    scrollFrame = undefined;
    if (!source.isConnected || !drag?.position) return;
    const { clientX, clientY } = drag.position;
    if (!scrollFlowDropAtEdge(target, clientX, clientY)) return;
    highlightTarget(drag.position);
    scrollFrame = requestAnimationFrame(scrollAtEdge);
  };
  source.classList.add('provider-pointer-drag');
  source.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    // Safari can select page text when a drag starts on the non-interactive grip.
    if (source.classList.contains('flow-drag-grip')) event.preventDefault();
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
    source.setPointerCapture(event.pointerId);
  });
  source.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    if (!drag.items) {
      if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 6) return;
      drag.items = providers();
      source.setAttribute('data-provider-dragging', '');
    }
    drag.position = { clientX: event.clientX, clientY: event.clientY };
    highlightTarget(drag.position);
    if (autoScroll && scrollFrame === undefined) scrollFrame = requestAnimationFrame(scrollAtEdge);
  });
  source.addEventListener('pointerup', event => {
    if (drag?.id !== event.pointerId || !drag.items) return;
    const destination = targetAt(event);
    clearTarget();
    suppressClick = true;
    setTimeout(() => { suppressClick = false; }, 0);
    destination?.dispatchEvent(new CustomEvent('provider-drop', {
      detail: { ...projectContext(context), providers: [...new Set(drag.items.map(item => item.id))] },
    }));
  });
  source.addEventListener('lostpointercapture', event => {
    if (drag?.id !== event.pointerId) return;
    if (scrollFrame !== undefined) cancelAnimationFrame(scrollFrame);
    scrollFrame = undefined;
    drag = undefined;
    source.removeAttribute('data-provider-dragging');
    clearTarget();
  });
  source.addEventListener('click', event => {
    if (suppressClick && event.detail) event.stopImmediatePropagation();
  }, true);
  return source;
}

function showDroppedSetup(title, draft) {
  revealActivityEditor(setupNameForm(null, 'create', null, draft), title);
}

function openDroppedSetup(draft) {
  const sequence = viewSequence;
  navigate('setups');
  if (sequence !== viewSequence) showDroppedSetup(view.querySelector('.heading'), draft);
}

function setupRowSelection(kind, model, context, apply, isCurrent) {
  const selection = new Set();
  const chosenRows = () => [...selection].sort((left, right) => left - right);
  const batch = tableBatchActions();
  const actions = batch.element;
  const remove = button('Remove selected rows', event => apply({ operation: 'remove-many', kind, rows: chosenRows() }, event.currentTarget), 'quiet-button danger-button');
  let open, assess;
  let opening = false;
  const providers = () => chosenRows().flatMap(index => model[index].entries.map(entry => entry.id).filter(Boolean));
  const active = () => chosenRows().filter(index => model[index].active);
  if (kind === 'inv') {
    open = button('Open selected processes', async () => {
      opening = true;
      update();
      try {
        const result = await request('activity/manage', { ...context, operation: 'open-selected', activities: providers() });
        if (isCurrent()) openActivities(result.activities);
      } catch (error) { if (isCurrent()) showMessage(error.message, true); }
      finally { opening = false; update(); }
    });
    assess = button('Open selected rows in edges', () => openEdges(context.name, { version: context.version, rows: active() }));
    actions.append(open, assess);
  }
  actions.append(remove);
  const update = () => {
    batch.update(selection.size);
    if (open) open.disabled = opening || !providers().length;
    if (assess) assess.disabled = !active().length;
  };
  update();
  return { actions, selection, update };
}

function setupReorderTable(headings, rows, kind, apply, busy, { selection, update }) {
  const gripLabel = kind === 'inv' ? 'reference flow' : 'impact category';
  let drag;
  let marker;
  let scrollFrame;
  let suppressClick = false;
  const clearMarker = () => {
    marker?.removeAttribute('data-setup-insertion');
    marker = undefined;
  };
  const editableRows = rows.map(({ cells, index }) => {
    const grip = button('↕', () => {
      if (selection.has(index)) selection.delete(index);
      else selection.add(index);
      grip.setAttribute('aria-pressed', String(selection.has(index)));
      update();
    }, 'quiet-button setup-reorder-grip');
    grip.title = rows.length > 1 ? 'Select this row or drag it to move' : 'Select this row';
    grip.setAttribute('aria-label', `Select ${gripLabel} ${index + 1}`);
    grip.setAttribute('aria-pressed', String(selection.has(index)));
    grip.addEventListener('pointerdown', event => {
      if (rows.length < 2 || busy() || !event.isPrimary || event.button !== 0) return;
      drag = { index, id: event.pointerId, x: event.clientX, y: event.clientY, active: false };
      grip.setPointerCapture(event.pointerId);
    });
    return [grip, ...cells];
  });
  const grid = table(['Select / move', ...headings], editableRows);
  const body = grid.querySelector('tbody');
  rows.forEach(({ index }, position) => { body.rows[position].dataset.setupRow = index; });
  const targetRow = (x, y) => {
    const row = document.elementFromPoint(x, y)?.closest('tr[data-setup-row]');
    return row?.parentElement === body ? row : null;
  };
  const afterRow = (y, row) => y > row.getBoundingClientRect().top + row.offsetHeight / 2;
  const markTarget = () => {
    if (!grid.isConnected) return;
    const { x, y } = drag;
    const scrolled = scrollRegionAtEdge(view, x, y);
    clearMarker();
    marker = targetRow(x, y);
    if (marker) marker.dataset.setupInsertion = afterRow(y, marker) ? 'after' : 'before';
    if (scrolled) scrollFrame = requestAnimationFrame(markTarget);
  };
  body.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    if (!drag.active && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 6) return;
    drag.active = true;
    drag.x = event.clientX;
    drag.y = event.clientY;
    cancelAnimationFrame(scrollFrame);
    markTarget();
  });
  body.addEventListener('pointerup', event => {
    if (drag?.id !== event.pointerId || !drag.active) return;
    suppressClick = true;
    setTimeout(() => { suppressClick = false; }, 0);
    const row = targetRow(event.clientX, event.clientY);
    if (!row || busy()) return;
    // Filtering and grouping can change the visible positions without changing saved row indices.
    const beforeRow = Number(row.dataset.setupRow) + Number(afterRow(event.clientY, row));
    const moving = selection.has(drag.index) ? [...selection] : [drag.index];
    apply({ operation: 'reorder', kind, rows: moving, beforeRow });
  });
  body.addEventListener('lostpointercapture', event => {
    if (drag?.id !== event.pointerId) return;
    drag = undefined;
    cancelAnimationFrame(scrollFrame);
    clearMarker();
  });
  body.addEventListener('click', event => {
    if (!suppressClick || event.detail === 0) return;
    event.preventDefault();
    event.stopPropagation();
  }, true);
  return grid;
}

async function reviewScenarioChange(container, submit) {
  let confirmation;
  while (container.isConnected) {
    try {
      return await submit(confirmation);
    } catch (error) {
      if (error.code !== 'scenario-duplicate-review') throw error;
      if (!container.isConnected || !await confirmScenarioDuplicates(container, error.data)) return;
      confirmation = error.data.confirmation;
    }
  }
}

function confirmScenarioDuplicates(container, { repeated, overlap, rows }) {
  const dialog = node('dialog', 'scenario-duplicate-dialog');
  dialog.setAttribute('aria-label', 'Duplicate scenario exchanges');
  dialog.append(node('h2', '', 'Duplicate scenario exchanges'));
  const exchangeCount = count => `${count} ${count === 1 ? 'exchange appears' : 'exchanges appear'}`;
  if (repeated) dialog.append(node('p', '', `${exchangeCount(repeated)} more than once in the selected file. The last row for each exchange takes precedence.`));
  if (overlap) dialog.append(node('p', '', `${exchangeCount(overlap)} in more than one file. The later file in the setup takes precedence for each shared exchange.`));

  const preview = node('div');
  const pageSize = 20;
  let start = 0;
  const previous = button('Previous rows', () => { start -= pageSize; showPage(); });
  const next = button('Next rows', () => { start += pageSize; showPage(); });
  const count = node('span', 'muted');
  count.setAttribute('aria-live', 'polite');
  function showPage() {
    const grid = table(['File in setup order', 'Scenario row', 'From', 'To', 'Flow type'], rows.slice(start, start + pageSize));
    grid.tabIndex = 0;
    grid.setAttribute('role', 'region');
    grid.setAttribute('aria-label', 'Duplicate exchange rows');
    preview.replaceChildren(grid);
    count.textContent = `${start + 1}–${Math.min(start + pageSize, rows.length)} of ${rows.length} rows`;
    previous.disabled = start === 0;
    next.disabled = start + pageSize >= rows.length;
  }
  showPage();
  dialog.append(preview);
  if (rows.length > pageSize) {
    const pages = node('div', 'row-actions');
    pages.append(previous, count, next);
    dialog.append(pages);
  }
  const actions = node('div', 'row-actions');
  const cancel = button('Cancel', () => dialog.close());
  cancel.autofocus = true;
  actions.append(cancel, button('Continue with duplicates', () => dialog.close('continue'), 'primary-button'));
  dialog.append(actions);
  container.append(dialog);
  return new Promise(resolve => {
    dialog.addEventListener('close', () => {
      dialog.remove();
      resolve(dialog.returnValue === 'continue');
    }, { once: true });
    dialog.showModal();
  });
}

function scenarioPanel(setupContext, state) {
  const setup = setupContext.name;
  const content = node('div');
  const fileTables = state.scenarioTables ||= new Map();
  const help = node('details');
  const guidance = node('ul');
  guidance.append(
    node('li', '', 'Flow scenarios change exchange amounts. Copy a process or flow for a scenario file, then paste it into the flow template.'),
    node('li', '', 'Parameter scenarios vary Project parameters by Name and Group. The parameter template includes existing defaults.'),
    node('li', '', 'Combine files to run every combination of scenario names, or extend files to match shared names. Download All scenarios for the full merged flow table or Selected scenarios for the cases saved to run.'),
    node('li', '', 'Comment rows starting with # and columns starting with _ are skipped during import.'),
  );
  help.append(node('summary', '', 'Scenario modeling help'), guidance);
  const controls = node('form', 'project-form');
  const files = node('input');
  files.type = 'file';
  files.accept = '.xlsx,.xls,.csv,.feather,.bz2,.gz,.tar,.xz,.zip';
  files.required = true;
  const advanced = node('details');
  advanced.append(node('summary', '', 'File options'));
  const sheet = node('select');
  const worksheetField = settingsField('Excel worksheet', sheet);
  worksheetField.hidden = true;
  const separator = node('select');
  separator.append(new Option('Automatic', ''), new Option('Semicolon', ';'), new Option('Comma', ','), new Option('Tab', '\t'));
  const replacements = node('textarea');
  replacements.placeholder = 'Database in file = Database in Project';
  advanced.append(settingsField('CSV separator', separator),
    settingsField('Replacement databases, one per line', replacements));
  const upload = node('button', 'primary-button', 'Load scenario file');
  upload.type = 'submit';
  const linkFields = node('div', 'project-form');
  const linkReview = node('fieldset', 'scenario-database-links', node('legend', '', 'Link scenario databases'));
  linkReview.hidden = true;
  const clearScenarioFile = button('Clear scenario file', () => {
    updateFile(replacing);
    showMessage('');
    files.focus();
  });
  clearScenarioFile.hidden = true;
  linkReview.append(linkFields, clearScenarioFile);
  const linkChoices = new Map();
  const resetLinks = () => {
    linkChoices.clear();
    linkFields.replaceChildren();
    linkReview.hidden = clearScenarioFile.hidden = true;
  };
  const reviewLinks = ({ missingDatabases, availableDatabases }, saved = new Map()) => {
    for (const name of missingDatabases) {
      if (linkChoices.has(name)) continue;
      const select = node('select');
      select.append(new Option('Choose a database', ''), ...availableDatabases.map(database => new Option(database, database)));
      linkChoices.set(name, select);
      const field = node('div', 'scenario-database-choice', settingsField(`Replacement for ${name}`, select));
      if (saved.has(name)) {
        const target = saved.get(name);
        select.value = availableDatabases.includes(target) ? target : '';
        field.append(button('Remove mapping', () => {
          linkChoices.delete(name);
          field.remove();
          linkReview.hidden = !linkChoices.size;
        }));
      }
      linkFields.append(field);
    }
    linkReview.hidden = !linkChoices.size;
  };
  const options = node('div');
  const validationReport = node('fieldset', 'scenario-validation-report');
  validationReport.hidden = true;
  const resetValidationReport = () => {
    validationReport.replaceChildren();
    validationReport.hidden = true;
  };
  const downloadScenario = async (values, fallback) => {
    const params = new URLSearchParams({ ...context, ...values });
    const reply = await fetch(`/api/scenarios/download?${params}`, { headers: { Authorization: `Bearer ${token}` } });
    if (!reply.ok) await readResponse(reply);
    const filename = /filename="([^"]+)"/.exec(reply.headers.get('Content-Disposition'))?.[1] || fallback;
    downloadBlob(filename, await reply.blob());
  };
  const showValidationReport = ({ report, filename, failedCount, rows, error, code }) => {
    const kind = code === 'scenario-amount-report' ? 'amount' : 'link';
    const title = node('legend', '', `Scenario ${kind} report`);
    const summary = node('p', '', `${filename} · ${failedCount} failed ${failedCount === 1 ? 'exchange' : 'exchanges'}`);
    summary.tabIndex = -1;
    const scope = node('select');
    scope.append(new Option('Failed rows', 'failed'), new Option('All rows with failure flags', 'all'));
    const format = node('select');
    format.append(new Option('Excel', 'xlsx'), new Option('CSV', 'csv'));
    const downloadReport = button(`Download ${kind} report`, async () => {
      downloadReport.disabled = true;
      try {
        await downloadScenario({ kind: `${kind}-report`, report, scope: scope.value, format: format.value },
          `scenario-${kind}-report.${format.value}`);
      } catch (failure) { if (downloadReport.isConnected) showMessage(failure.message, true); }
      finally { downloadReport.disabled = false; }
    });
    const actions = node('div', 'project-form');
    actions.append(settingsField('Report rows', scope), settingsField('Report format', format), downloadReport);
    validationReport.replaceChildren(title, summary, node('p', 'muted', error));
    if (failedCount > rows.length) validationReport.append(node('p', 'muted', `Showing the first ${rows.length} failed exchanges.`));
    const headings = ['From Activity', 'From database', 'To Activity', 'To database'];
    if (kind === 'amount') headings.push('Invalid scenario amounts');
    const exchanges = table(headings, rows);
    exchanges.querySelector('table').setAttribute('aria-label', 'Failed scenario exchanges');
    validationReport.append(exchanges, actions);
    validationReport.hidden = false;
    summary.focus();
  };
  let replacing;
  let inspecting;
  const restoreLinks = () => {
    resetLinks();
    if (!replacing) return;
    const saved = new Map(Object.entries(replacing.replacements));
    reviewLinks({ missingDatabases: [...saved.keys()], availableDatabases: project.databases.map(item => item.name) }, saved);
  };
  const resetWorksheets = () => {
    inspecting?.abort();
    inspecting = undefined;
    sheet.replaceChildren(new Option('First matching worksheet', ''));
    sheet.disabled = false;
    worksheetField.hidden = true;
    upload.disabled = false;
  };
  const updateFile = file => {
    replacing = file;
    controls.reset();
    resetValidationReport();
    resetWorksheets();
    restoreLinks();
    replacementStatus.hidden = cancelReplacement.hidden = !file;
    replacementStatus.textContent = file ? `Replacing ${file.name}` : '';
    upload.textContent = file ? 'Replace scenario file' : 'Load scenario file';
    if (!file) return;
    separator.value = file.separator;
    files.focus();
  };
  const replacementStatus = node('p', 'muted');
  replacementStatus.setAttribute('aria-live', 'polite');
  const cancelReplacement = button('Cancel replacement', () => updateFile());
  replacementStatus.hidden = cancelReplacement.hidden = true;
  controls.append(replacementStatus, settingsField('Scenario file', files), worksheetField, advanced, upload, cancelReplacement, linkReview);
  content.append(help, controls, validationReport, options);
  const context = { ...projectContext(setupContext), setup };
  files.addEventListener('change', async () => {
    resetValidationReport();
    resetWorksheets();
    if (!clearScenarioFile.hidden) restoreLinks();
    const file = files.files[0];
    if (!file || !/\.xlsx?$/i.test(file.name)) return;
    const inspection = new AbortController();
    inspecting = inspection;
    worksheetField.hidden = false;
    sheet.options[0].text = 'Reading worksheets…';
    sheet.disabled = upload.disabled = true;
    try {
      const params = new URLSearchParams({ ...context, filename: file.name });
      if (replacing) params.set('replace', replacing.id);
      const reply = await fetch(`/api/scenarios/worksheets?${params}`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: file, signal: inspection.signal,
      });
      const { worksheets, preferred } = await readResponse(reply);
      if (inspecting !== inspection || !controls.isConnected) return;
      sheet.append(...worksheets.map((name, index) => new Option(name, index)));
      sheet.value = preferred === null ? '' : String(preferred);
    } catch (error) {
      if (inspecting === inspection && controls.isConnected) showMessage(error.message, true);
    } finally {
      if (inspecting === inspection) {
        inspecting = undefined;
        sheet.options[0].text = 'First matching worksheet';
        sheet.disabled = upload.disabled = false;
      }
    }
  });
  const save = async (values, control) => {
    control.disabled = true;
    try {
      const data = await reviewScenarioChange(content, duplicateConfirmation =>
        request('scenarios', { ...context, version: setupContext.version, ...values, duplicateConfirmation }));
      if (!data || !control.isConnected) return false;
      renderSaved(data);
      return true;
    } catch (error) {
      showMessage(error.message, true);
      return false;
    }
    finally { control.disabled = false; }
  };
  const renderSaved = data => {
    setupContext.version = data.version;
    project.setupVersions = { ...project.setupVersions, [setup]: data.version };
    render(data);
  };
  const render = data => {
    const filesById = new Set(data.files.map(file => file.id));
    for (const id of fileTables.keys()) {
      if (!filesById.has(id)) fileTables.delete(id);
    }
    const rowControls = node('div', 'project-form');
    const type = node('select');
    type.append(new Option('Combine all scenario names', 'product'), new Option('Extend matching names', 'addition'));
    type.value = data.mode;
    type.addEventListener('change', async () => {
      if (!await save({ operation: 'mode', mode: type.value }, type)) {
        type.value = data.mode;
        if (type.isConnected) type.focus();
      }
    });
    const exportFormat = node('select');
    exportFormat.append(new Option('Excel', 'xlsx'), new Option('CSV', 'csv'));
    const kind = node('select');
    kind.append(new Option('Flow scenario template', 'flow'), new Option('Parameter scenario template', 'parameter'));
    if (data.files.length) {
      kind.append(new Option('Selected scenarios', 'export'), new Option('All scenarios', 'export-all'));
    }
    const downloadButton = button('Download', async () => {
      try {
        await downloadScenario({ kind: kind.value, format: exportFormat.value }, `scenarios.${exportFormat.value}`);
      } catch (error) { showMessage(error.message, true); }
    });
    if (data.files.length) rowControls.append(settingsField('Combine files', type));
    rowControls.append(settingsField('Download', kind), settingsField('File format', exportFormat), downloadButton);
    options.replaceChildren(rowControls);
    if (data.error) options.append(node('p', 'empty', data.error));
    if (data.selectionReset) options.append(node('p', 'muted', 'Scenario columns changed. All valid scenarios are included again.'));
    if (!data.files.length) return;
    const form = node('form');
    const fieldset = node('fieldset', 'scenario-selection');
    const fileChecks = [];
    const renderFiles = [];
    const combinations = new Map();
    const count = node('p', 'muted');
    count.setAttribute('role', 'status');
    const savedNames = new Set(data.included);
    let pending = data;
    const apply = selection => {
      pending = selection;
      const included = new Set(selection.included);
      for (const [name, check] of combinations) check.checked = included.has(name);
      fileChecks.forEach((checks, fileIndex) => checks.forEach((check, index) => {
        check.checked = selection.fileFlags[fileIndex][index];
      }));
      renderFiles.forEach(renderFile => renderFile());
      const changed = included.size !== savedNames.size || [...included].some(name => !savedNames.has(name));
      count.textContent = `Selected scenarios: ${included.size} of ${data.combinations.length}${changed ? ' · Unsaved selection' : ''}`;
    };
    const preview = async (values, control) => {
      fieldset.disabled = true;
      try {
        apply(await request('scenarios', { ...context, operation: 'preview-selection', selectionBasis: data.selectionBasis,
          included: pending.included, ...values }));
      } catch (error) {
        apply(pending);
        if (form.isConnected) showMessage(error.message, true);
      } finally {
        fieldset.disabled = false;
        if (control.isConnected && document.activeElement === document.body) control.focus();
      }
    };
    const attachedFiles = table(['Scenario file', 'Scenarios', 'Actions'], data.files.map((file, row) => {
      const actions = node('div', 'graph-controls');
      actions.append(button('Replace file', () => {
        if (!upload.disabled) updateFile(file);
      }), button('Remove file', event => save({ operation: 'remove', row, id: file.id }, event.currentTarget)));
      if (data.error) return [file.name, file.scenarios.join(', '), actions];
      const choices = node('div', 'scenario-file-choices');
      const records = file.scenarios.map(name => {
        const checkbox = node('input');
        checkbox.type = 'checkbox';
        checkbox.setAttribute('aria-label', data.files.length > 1 ? `Include ${name} from ${file.name}` : name);
        if (data.mode === 'addition' && !data.combinations.includes(name)) {
          checkbox.disabled = true;
          checkbox.title = 'Extend mode uses names shared by all files.';
        }
        checkbox.addEventListener('change', () => preview({ file: file.id, name, active: checkbox.checked }, checkbox));
        return { name, checkbox };
      });
      if (!fileTables.has(file.id)) fileTables.set(file.id, {});
      const columns = [['name', 'Scenario'], ['status', 'Status']];
      const tableOptions = localTableOptions(columns, {
        title: 'Scenario table options', filterLabel: 'Filter scenario column', groupLabel: 'Group scenarios by',
      }, renderFile, { hidden: ['status'], state: fileTables.get(file.id) });
      let grid;
      function renderFile() {
        const visible = tableOptions.visibleColumns();
        for (const record of records) {
          record.status = record.checkbox.disabled ? 'Unavailable' : record.checkbox.checked ? 'Included' : 'Excluded';
        }
        const ordered = tableOptions.groupRows(tableOptions.filterRows(records));
        const nextGrid = ordered.length ? table(['Include', ...visible.map(([, label]) => label)],
          ordered.map(record => [record.checkbox, ...visible.map(([field]) => record[field])]))
          : node('p', 'empty', 'No scenarios match these filters.');
        nextGrid.querySelector('table')?.setAttribute('aria-label', `Scenarios from ${file.name}`);
        tableOptions.addGroups(nextGrid, ordered, file.id);
        if (grid) grid.replaceWith(nextGrid);
        else choices.append(nextGrid);
        grid = nextGrid;
      }
      choices.append(tableOptions.details);
      fileChecks.push(records.map(record => record.checkbox));
      renderFiles.push(renderFile);
      return [file.name, choices, actions];
    }));
    fieldset.append(attachedFiles);
    options.append(fieldset);
    if (data.error) return;
    const selections = node('div', 'project-form');
    if (data.files.length > 1) {
      for (const name of data.combinations) {
        const [label, checkbox] = settingCheckbox(name, false);
        combinations.set(name, checkbox);
        checkbox.addEventListener('change', () => preview({
          included: [...combinations].filter(([, field]) => field.checked).map(([name]) => name),
        }, checkbox));
        selections.append(label);
      }
    }
    const submit = node('button', 'quiet-button', 'Save included scenarios');
    submit.type = 'submit';
    submit.dataset.saveScenarios = '';
    selections.append(
      button('Select all', event => preview({ included: data.combinations }, event.currentTarget)),
      button('Clear selection', event => preview({ included: [] }, event.currentTarget)), submit);
    form.append(selections);
    fieldset.append(count, form);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      fieldset.disabled = true;
      try {
        if (await save({ operation: 'selection', included: pending.included, selectionBasis: data.selectionBasis }, submit)) {
          options.querySelector('[data-save-scenarios]')?.focus();
        }
      } finally { fieldset.disabled = false; }
    });
    apply(data);
  };
  controls.addEventListener('submit', async event => {
    event.preventDefault();
    const file = files.files[0];
    if (!file || upload.disabled) return;
    resetValidationReport();
    let canceled = false;
    upload.disabled = files.disabled = cancelReplacement.disabled = linkReview.disabled = true;
    try {
      const mapping = new Map();
      for (const line of replacements.value.split('\n').filter(line => line.trim())) {
        const parts = line.split('=').map(part => part.trim());
        if (parts.length !== 2 || !parts[0] || !parts[1]) throw new Error('Enter one original and replacement database per line, separated by =.');
        mapping.set(parts[0], parts[1]);
      }
      for (const [name, choice] of linkChoices) {
        if (choice.value) mapping.set(name, choice.value);
        else if (!mapping.has(name)) {
          linkReview.disabled = false;
          choice.focus();
          throw new Error(`Choose a replacement for ${name}.`);
        }
      }
      const params = new URLSearchParams({ ...context, version: setupContext.version, filename: file.name,
        replacements: JSON.stringify(Object.fromEntries(mapping)) });
      if (replacing) params.set('replace', replacing.id);
      if (sheet.value) params.set('sheet', sheet.value);
      if (separator.value) params.set('separator', separator.value);
      const data = await reviewScenarioChange(content, async confirmation => {
        if (confirmation) params.set('duplicateConfirmation', confirmation);
        const reply = await fetch(`/api/scenarios/upload?${params}`, {
          method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: file,
        });
        return readResponse(reply);
      });
      if (controls.isConnected) {
        if (data) renderSaved(data);
        else canceled = true;
        updateFile();
        showMessage('');
      }
    } catch (error) {
      if (!controls.isConnected) return;
      if (error.code === 'scenario-database-links') {
        linkReview.disabled = false;
        reviewLinks(error.data);
        clearScenarioFile.hidden = false;
        linkChoices.get(error.data.missingDatabases[0]).focus();
        showMessage('');
      } else if (error.code === 'scenario-link-report' || error.code === 'scenario-amount-report') {
        showMessage('');
        showValidationReport(error.data);
      } else showMessage(error.message, true);
    } finally {
      upload.disabled = files.disabled = cancelReplacement.disabled = linkReview.disabled = false;
      if (canceled) files.focus();
    }
  });
  request(`scenarios?${new URLSearchParams({ setup })}`).then(data => {
    if (content.isConnected) render(data);
  }).catch(error => {
    if (content.isConnected) options.replaceChildren(node('p', 'empty', error.message));
  });
  return panel('Scenarios', content);
}

function setupNameForm(setup, operation = 'create', product, draft) {
  const form = node('form', 'project-form');
  const name = node('input');
  name.required = true;
  name.value = setup?.name || (product?.referenceProduct || product?.name || '');
  const submit = node('button', 'primary-button', 'Save setup');
  submit.type = 'submit';
  if (draft) {
    const count = new Set(draft.providers).size;
    const summary = draft.fromSelection ? `${count} selected ${count === 1 ? 'reference flow' : 'reference flows'} will be added.` :
      count === 1 ? '1 product will be added as a reference flow.' : `${count} products will be added as separate reference flows.`;
    form.append(node('p', 'muted setup-drop-summary', summary));
  }
  form.append(settingsField('Calculation setup name', name), submit,
    button('Cancel', () => form.closest('.activity-editor').remove()));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      const result = await request('calculation/setup', { ...projectContext(draft), operation, name: setup?.name || name.value,
        destination: name.value, version: setup?.version, entries: product ? [{ id: product.id, amount: 1 }] : undefined,
        droppedProducts: draft?.fromSelection ? undefined : draft?.providers,
        selectedProducts: draft?.fromSelection ? draft.providers : undefined });
      setEditorDraft(form, false);
      if (operation === 'rename' && result.name !== setup.name) forgetOpenView('Setup', setup.name);
      project = await request('project');
      if (modelPaneBody.contains(form)) showModelPaneSection('setups');
      showMessage('');
      openSetup(result.name);
    } catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  return trackEditorDraft(panel(operation === 'create' ? 'New calculation setup' : `${operation[0].toUpperCase()}${operation.slice(1)} calculation setup`, form));
}

function setupDemandForm(apply, row, index) {
  const content = node('div');
  const items = node('div', 'setup-demand-items');
  const form = node('form', 'project-form');
  const [picker, product] = activityPicker('products', 'Product or waste');
  const entries = new Map();
  const add = entry => {
    if (entries.has(entry.id)) return;
    const container = node('div', 'project-form');
    const label = [entry.product || entry.referenceProduct || entry.name, entry.location, entry.database, entry.type === 'waste' ? 'Waste' : ''].filter(Boolean).join(' · ');
    const amount = node('input');
    amount.type = 'number';
    amount.step = 'any';
    amount.required = true;
    amount.value = entry.amount;
    if (entry.id) amount.title = `Activity ID ${entry.id}`;
    amount.setAttribute('form', 'setup-demand-form');
    entries.set(entry.id, amount);
    container.append(settingsField(`${label} (${entry.unit || 'amount'})`, amount), button('Remove product from demand', () => {
      setEditorDraft(items);
      entries.delete(entry.id);
      container.remove();
    }));
    items.append(container);
  };
  row?.entries.forEach(add);
  const submit = node('button', 'primary-button', 'Save reference flow');
  submit.type = 'submit';
  form.id = 'setup-demand-form';
  form.append(picker, button('Add to demand', async () => {
    if (!product.value) return showMessage('Choose a product or waste to add.', true);
    try {
      add({ ...await request(`activity?id=${encodeURIComponent(product.value)}`), amount: 1 });
      setEditorDraft(items);
    }
    catch (error) { showMessage(error.message, true); }
  }), submit, button('Cancel', () => content.closest('.activity-editor').remove()));
  form.addEventListener('submit', event => {
    event.preventDefault();
    apply({ operation: row ? 'edit' : 'add', kind: 'inv', row: index,
      entries: [...entries].map(([id, amount]) => ({ id, amount: amount.valueAsNumber })) }, submit);
  });
  content.append(items, form);
  return trackEditorDraft(panel(row ? 'Edit reference flow' : 'New reference flow', content));
}

function setupCategoryForm(apply, row, index) {
  const form = node('form', 'project-form');
  const select = node('select');
  select.required = true;
  select.append(new Option('Choose an impact category', ''));
  request('impact-categories').then(({ categories }) => {
    select.append(...categories.map(item => new Option(`${item.name.join(' › ')}${item.unit ? ` (${item.unit})` : ''}`, JSON.stringify(item.name))));
    if (row) select.value = JSON.stringify(row.name);
  }).catch(error => showMessage(error.message, true));
  const submit = node('button', 'primary-button', 'Save selection');
  submit.type = 'submit';
  form.append(settingsField('Impact category', select), submit, button('Cancel', () => form.closest('.activity-editor').remove()));
  form.addEventListener('submit', event => {
    event.preventDefault();
    apply({ operation: row ? 'edit' : 'add', kind: 'ia', row: index, category: JSON.parse(select.value) }, submit);
  });
  return trackEditorDraft(panel('Impact category selection', form));
}

function currentBrowserView(target, sequence) {
  return sequence === (target === view ? viewSequence : modelPaneSequence);
}

function nextBrowserView(target) {
  return target === view ? ++viewSequence : ++modelPaneSequence;
}

function canLeaveModelPane() {
  const pending = [...drafts].filter(draft => draft instanceof HTMLElement && modelPaneBody.contains(draft));
  if (pending.length && !window.confirm('Discard unsaved edits in the Activity Browser pane?')) return false;
  for (const draft of pending) setDraft(project, draft, false);
  return true;
}

function showModelPaneSection(section) {
  if (!canLeaveModelPane()) return;
  const sequence = nextBrowserView(modelPaneBody);
  modelPaneBody.scrollTo(0, 0);
  modelPaneFullView.dataset.view = section;
  for (const item of modelPaneTabs.children) {
    const active = item.dataset.browse === section;
    item.setAttribute('aria-selected', String(active));
    item.tabIndex = active ? 0 : -1;
    if (active) {
      modelPaneBody.setAttribute('aria-labelledby', item.id);
      modelPaneFullView.title = `Open full view of ${item.textContent}`;
    }
  }
  if (section === 'categories') return openCategories(sequence, '', modelPaneBody);
  if (section === 'setups') return openSetupList(sequence, modelPaneBody);
  modelPaneBody.setAttribute('aria-busy', 'false');
  modelPaneBody.replaceChildren(databasePanel(false, database => openDatabase(database, { target: modelPaneBody })));
}

function syncModelPane() {
  const openKind = openViews.get(visibleOpenView)?.kind;
  const show = currentView === 'activity-browser' || (modelingViews.has(currentView) && openKind && openKind !== 'Page');
  modelPane.hidden = !project || !show;
  updatePaneDividers();
  if (modelPane.hidden) return;
  const identity = JSON.stringify([project.directory, project.identity, project.revision]);
  if (identity !== modelPaneProject) {
    modelPaneProject = identity;
    showModelPaneSection('databases');
  }
}

function readPaneLayout() {
  let saved;
  try { saved = JSON.parse(localStorage.getItem(paneLayoutKey)); } catch {}
  return Object.fromEntries(Object.entries(paneDefaults).map(([name, defaults]) => {
    const values = saved?.[name];
    const width = Number.isFinite(values?.width) ? Math.max(minimumPaneWidth, Math.min(maximumPaneWidth, values.width)) : defaults.width;
    return [name, { ...defaults, width, collapsed: values?.collapsed === true,
      ...(name === 'outputs' ? { open: values?.open === true } : { narrowOpen: values?.narrowOpen === true }) }];
  }));
}

function savePaneLayout() {
  try { localStorage.setItem(paneLayoutKey, JSON.stringify(paneLayout)); } catch {}
}

function paneWidthBounds() {
  const share = Number.parseFloat(getComputedStyle(contentLayout).getPropertyValue('--pane-width-limit')) / 100;
  const maximum = Math.min(maximumPaneWidth, Math.floor(contentLayout.clientWidth * share));
  return { minimum: Math.min(minimumPaneWidth, maximum), maximum };
}

function updatePaneDividers() {
  const { minimum, maximum } = paneWidthBounds();
  for (const { element } of Object.values(panes)) {
    if (element.hidden || element.hasAttribute('data-collapsed')) continue;
    const divider = element.querySelector('.pane-resize');
    divider.setAttribute('aria-valuemin', minimum);
    divider.setAttribute('aria-valuemax', maximum);
    const width = Math.round(element.getBoundingClientRect().width);
    divider.setAttribute('aria-valuenow', Math.max(minimum, Math.min(maximum, width)));
  }
}

function renderPaneLayout(name) {
  const { element, label, direction } = panes[name];
  const { open, width, narrowOpen } = paneLayout[name];
  const collapsed = paneLayout[name].collapsed || (name === 'model' && compactViewLayout.matches && !narrowOpen);
  const toggle = element.querySelector('.pane-toggle');
  contentLayout.style.setProperty(`--${name}-pane-width`, `${width}px`);
  element.toggleAttribute('data-collapsed', collapsed);
  for (const item of element.querySelectorAll('.pane-body, .pane-resize, .model-pane-controls')) item.hidden = collapsed;
  toggle.setAttribute('aria-expanded', String(!collapsed));
  toggle.setAttribute('aria-label', `${collapsed ? 'Expand' : 'Collapse'} ${label}`);
  toggle.textContent = collapsed === (direction > 0) ? '›' : '‹';
  if (name === 'outputs') {
    element.hidden = !project || !open;
    projectActions.querySelector('[data-view="outputs"]').setAttribute('aria-expanded', String(open && !collapsed));
  }
  updatePaneDividers();
}

function enablePaneLayout(name, { element, direction }) {
  const divider = element.querySelector('.pane-resize');
  const resize = width => {
    const { minimum, maximum } = paneWidthBounds();
    paneLayout[name].width = Math.max(minimum, Math.min(maximum, Math.round(width)));
    renderPaneLayout(name);
  };
  element.querySelector('.pane-toggle').addEventListener('click', () => {
    const state = paneLayout[name];
    const expanding = element.hasAttribute('data-collapsed');
    if (name === 'model' && compactViewLayout.matches) state.narrowOpen = expanding;
    state.collapsed = !expanding;
    renderPaneLayout(name);
    savePaneLayout();
    if (name === 'outputs' && !state.collapsed) openOutputs();
  });
  divider.addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    event.preventDefault();
    divider.setPointerCapture(event.pointerId);
    divider.focus({ preventScroll: true });
  });
  divider.addEventListener('pointermove', event => {
    if (!divider.hasPointerCapture(event.pointerId)) return;
    const { left, right } = element.getBoundingClientRect();
    resize(direction > 0 ? event.clientX - left : right - event.clientX);
  });
  divider.addEventListener('lostpointercapture', savePaneLayout);
  divider.addEventListener('keydown', event => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step) return;
    event.preventDefault();
    resize(element.getBoundingClientRect().width + step * direction * 20);
    savePaneLayout();
  });
  renderPaneLayout(name);
}

for (const [name, pane] of Object.entries(panes)) enablePaneLayout(name, pane);
new ResizeObserver(updatePaneDividers).observe(contentLayout);
compactViewLayout.addEventListener('change', () => renderPaneLayout('model'));
document.querySelector('#reset-layout').addEventListener('click', () => {
  paneLayout = structuredClone(paneDefaults);
  for (const name of Object.keys(panes)) renderPaneLayout(name);
  savePaneLayout();
});

modelPaneTabs.addEventListener('click', event => {
  const target = event.target.closest('[data-browse]');
  if (target) showModelPaneSection(target.dataset.browse);
});
function openModelPaneView(name) {
  const sequence = viewSequence;
  navigate(name);
  if (viewSequence === sequence || currentView !== name) return;
  const title = view.querySelector('h1');
  if (title) {
    title.tabIndex = -1;
    title.focus({ preventScroll: true });
  }
}
modelPaneFullView.addEventListener('click', () => openModelPaneView(modelPaneFullView.dataset.view));
document.querySelector('#project-parameters').addEventListener('click', () => openModelPaneView('parameters'));
modelPaneTabs.addEventListener('keydown', event => {
  const items = [...modelPaneTabs.children];
  const index = items.indexOf(event.target);
  const direction = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
  if (index < 0 || !direction) return;
  event.preventDefault();
  const target = items[(index + direction + items.length) % items.length];
  target.click();
  if (target.getAttribute('aria-selected') === 'true') target.focus();
});
function markNavigation(name, workspace) {
  selectOpenView();
  for (const item of document.querySelectorAll('.rail [data-view], .rail [data-workspace], .project-actions [data-view]')) {
    const active = item.dataset.workspace ? item.dataset.workspace === workspace :
      (item.dataset.view === name && !workspace) || (item.dataset.view === 'activity-browser' && modelingViews.has(name));
    if (active) item.setAttribute('aria-current', 'page');
    else item.removeAttribute('aria-current');
  }
}

function workspaceLinks(item) {
  const links = node('div', 'workspace-links');
  for (const [label, url] of [['Documentation', item.documentation], ['Repository', item.repository], ['Report an issue', item.issue_url]]) {
    links.append(externalLink(label, url, 'text-button'));
  }
  return links;
}

const workspaceDescriptions = {
  'Activity Browser': 'Edit inventories, set up calculations, and explore LCA results.',
  edges: 'Run a regionalized assessment and explore impacts and factors by geography.',
  CLIC: 'Find published datasets and import a reviewed inventory into your Project.',
  Premise: 'Build future inventories and export scenario packages for TRAILS or Pathways.',
  TRAILS: 'Calculate when exchanges and impacts occur for a selected reference flow.',
  Pathways: 'Compare impacts across models, pathways, regions, and years.',
  SHRECC: 'Assess hourly electricity impacts and publish annual or monthly inventories.',
  Regioinvent: 'Explore an example of regionalizing an inventory with trade data.',
  BrightPath: 'Explore an example of converting an inventory between formats.',
};

async function openWorkspaces(sequence) {
  const title = heading('Workspaces', project.project);
  title.classList.add('workspace-heading');
  view.replaceChildren(title);
  view.scrollTo(0, 0);
  view.setAttribute('aria-busy', 'true');
  try {
    const { workspaces } = await request('workspaces');
    if (sequence !== viewSequence) return;
    const cards = node('div', 'workspace-grid');
    const samples = node('div', 'workspace-grid');
    for (const item of workspaces.filter(item => item.name !== 'Activity Browser')) {
      const workspace = item.name.toLowerCase();
      const live = Object.hasOwn(workspacePages, workspace);
      const content = node('div', 'workspace-card-content');
      content.append(node('p', 'workspace-purpose', workspaceDescriptions[item.name]));
      if (live) content.append(node('p', 'muted workspace-version', item.installed ? `Installed version ${item.installed}` :
        `${item.reference_version} · Package unavailable locally`));
      const links = workspaceLinks(item);
      content.append(links);
      if (live) links.append(button('Sample', () => openSample(item.name), 'text-button'));
      const action = live ? button(`Open ${item.name}`, () => workspacePages[workspace](), 'primary-button') :
        button('Open sample', () => openSample(item.name), 'quiet-button');
      (live ? cards : samples).append(panel(item.name, content, action));
    }
    const modeling = node('div', 'workspace-card-content');
    modeling.append(node('p', 'workspace-purpose', workspaceDescriptions['Activity Browser']),
      button('Sample calculation setup', () => openSample('Activity Browser'), 'text-button'));
    cards.prepend(panel('Activity Browser', modeling, button('Open Activity Browser', openActivityBrowser, 'primary-button')));
    const demos = node('section', 'workspace-demos');
    const demoHeading = node('h2', '', 'Demonstrations');
    demoHeading.id = 'workspace-demonstrations';
    demos.setAttribute('aria-labelledby', demoHeading.id);
    demos.append(demoHeading, samples);
    view.append(cards, demos);
  } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
  finally { if (sequence === viewSequence) view.setAttribute('aria-busy', 'false'); }
}

function openEdges(selectedSetup, initial = {}) {
  const subtitle = 'Regionalized assessment';
  const projectName = project.project;
  const { page, restored, state } = liveWorkspace('edges', subtitle, 'edges',
    { setup: selectedSetup, capture: initial.id, rows: initial.rows?.join(','), project: selectedSetup || initial.id ? projectName : undefined });
  if (restored) {
    if (initial.showSetup) state.showSetup();
    return;
  }
  const form = node('form', 'project-form');
  const source = node('select');
  source.append(new Option('Saved calculation setup', 'setup'), new Option('One-off reference flow', 'reference'));
  const [picker, provider, providerQuery] = activityPicker('products', 'Product or waste', { preserveSelection: true });
  const amount = node('input');
  amount.type = 'number';
  amount.step = 'any';
  amount.value = '1';
  const oneOff = node('div', 'results-stack', picker);
  oneOff.append(settingsField('Reference-flow amount', amount),
    button('Review reference flow', () => capture({ reference: { id: provider.value, amount: amount.valueAsNumber } })));
  oneOff.hidden = true;
  const setupField = node('div', 'project-form');
  const setup = projectChoice(setupField, 'Calculation setup', 'setup', 'Choose a calculation setup');
  if (selectedSetup) setup.value = selectedSetup;
  const reference = node('div');
  const captureStatus = node('p', 'muted');
  captureStatus.setAttribute('role', 'status');
  let handoff;
  let latestCapture = 0;
  let pendingCapture = false;
  let setupAddress = state.address;
  let resultAddress;
  let section = 'setup';
  const updateAddress = () => {
    state.address = section === 'results' && resultAddress ? resultAddress : setupAddress;
    if (page.isConnected) history.replaceState(null, '', state.address);
  };
  const selected = new Map();
  const selectedRows = () => [...selected].filter(([, field]) => field.checked).map(([index]) => index);
  const saveHandoffAddress = () => {
    const params = new URLSearchParams({ workspace: 'edges' });
    if (handoff) {
      if (handoff.setup) params.set('setup', handoff.setup);
      params.set('capture', handoff.id);
      params.set('rows', selectedRows().join(','));
      params.set('project', page.isConnected ? project.project : projectName);
    }
    setupAddress = `?${params}`;
    updateAddress();
  };
  const renderHandoff = (captured, rows) => {
    reference.replaceChildren();
    selected.clear();
    handoff = captured;
    reviewed.checked = false;
    if (handoff) {
      reference.append(node('p', 'muted', handoff.setup ? `Captured from ${handoff.setup}` : 'Captured one-off reference flow'));
      for (const row of handoff.rows) {
        const [control, checkbox] = settingCheckbox(row.label, !row.error && (!rows || rows.includes(row.index)));
        checkbox.disabled = Boolean(row.error);
        checkbox.addEventListener('change', () => {
          reviewed.checked = false;
          saveHandoffAddress();
        });
        selected.set(row.index, checkbox);
        const providers = node('ul', 'demand-entries');
        for (const item of row.entries) {
          const link = button([item.name, item.product, item.location, item.database].filter(Boolean).join(' · '), () => openActivity(item.id), 'text-button');
          link.disabled = !item.id || Boolean(row.missingProviderIds?.includes(item.id));
          const entry = node('li', '', link);
          entry.append(node('span', '', `${item.amount} ${item.unit}`));
          providers.append(entry);
        }
        reference.append(control, providers);
        if (row.error) reference.append(node('p', 'muted', row.error));
      }
    }
    saveHandoffAddress();
  };
  const loadCapture = (id, context = projectContext()) =>
    request(`workspace/edges/capture?${new URLSearchParams({ ...context, id })}`);
  async function refreshCapturedProviders() {
    if (!handoff || pendingCapture) return;
    const { id } = handoff;
    const generation = latestCapture;
    const isCurrent = () => generation === latestCapture && handoff?.id === id;
    try {
      const captured = await loadCapture(id);
      if (isCurrent() && captured.rows.some((row, index) => {
        const previous = handoff.rows[index];
        return row.error !== previous.error || String(row.missingProviderIds) !== String(previous.missingProviderIds);
      })) {
        renderHandoff(captured, selectedRows());
      }
    } catch (error) {
      if (isCurrent()) captureStatus.textContent = error.message;
    }
  }
  const capture = async ({ id, rows, version, reference: oneOffReference } = {}) => {
    const generation = ++latestCapture;
    const name = setup.value;
    pendingCapture = Boolean(name || id || oneOffReference);
    reviewed.checked = false;
    captureStatus.textContent = pendingCapture ? 'Opening reference flows…' : '';
    if (!pendingCapture) {
      renderHandoff(null);
      return;
    }
    try {
      const context = projectContext();
      const captured = id
        ? await loadCapture(id, context)
        : await request('workspace/edges/capture', oneOffReference ?
          { ...context, reference: oneOffReference } : { ...context, setup: name, version });
      if (generation === latestCapture) {
        if (id && !captured.setup) {
          const entry = captured.rows[0]?.entries[0];
          source.value = 'reference';
          showSource();
          if (entry) {
            provider.append(new Option([entry.product || entry.name, entry.location, entry.database].filter(Boolean).join(' · '), entry.id));
            provider.value = entry.id;
            amount.value = entry.amount;
          }
        }
        renderHandoff(captured, rows);
        captureStatus.textContent = '';
      }
    } catch (error) { if (generation === latestCapture) captureStatus.textContent = error.message; }
    finally { if (generation === latestCapture) pendingCapture = false; }
  };
  const methods = node('select');
  methods.append(new Option('Choose a regionalized method', ''));
  const custom = node('input');
  custom.type = 'file';
  custom.accept = '.json';
  const [reviewField, reviewed] = settingCheckbox('I reviewed the selected providers and amounts', false);
  const run = node('button', 'primary-button', 'Run regionalized LCIA');
  run.type = 'submit';
  const stop = node('button', 'quiet-button', 'Stop');
  stop.type = 'button';
  stop.disabled = true;
  const runtime = node('p', 'muted');
  const status = node('p', 'muted');
  status.setAttribute('aria-live', 'polite');
  const result = node('div');
  const inputs = node('div');
  const views = node('nav', 'edges-views');
  views.setAttribute('aria-label', 'edges views');
  const setupView = button('Setup', () => selectView('setup'));
  const resultView = button('Results', () => selectView('results'));
  resultView.disabled = true;
  views.append(setupView, resultView);
  function selectView(next) {
    const enteringSetup = next === 'setup' && section !== 'setup';
    section = next;
    inputs.hidden = section !== 'setup';
    result.hidden = section !== 'results';
    setupView.setAttribute('aria-pressed', String(section === 'setup'));
    resultView.setAttribute('aria-pressed', String(section === 'results'));
    updateAddress();
    if (enteringSetup) refreshCapturedProviders();
  }
  page.addEventListener('workspace-resume', () => { if (section === 'setup') refreshCapturedProviders(); });
  state.showSetup = () => selectView('setup');
  let readiness;
  const check = button('Check local runtime', async () => {
    check.disabled = true;
    runtime.textContent = 'Checking edges…';
    try {
      let job = await request('workspace/probe', { tool: 'edges' });
      while (job.state === 'running') {
        await new Promise(resolve => setTimeout(resolve, 350));
        job = await request(`job?id=${encodeURIComponent(job.id)}`);
      }
      if (job.state !== 'complete') { runtime.textContent = job.error; return; }
      readiness = job.id;
      runtime.textContent = `edges ${job.result.version}`;
      methods.replaceChildren(new Option('Choose a regionalized method', ''),
        ...job.result.methods.map(([name], index) => new Option(name, index)));
    } catch (error) { runtime.textContent = error.message; }
    finally { check.disabled = false; }
  });
  const refresh = button('Refresh reference flows', () => {
    if (setup.value) capture({ rows: handoff?.setup === setup.value ? selectedRows() : undefined });
  });
  function showSource() {
    oneOff.hidden = source.value !== 'reference';
    setupField.hidden = refresh.hidden = !oneOff.hidden;
  }
  function invalidateCapture() {
    ++latestCapture;
    pendingCapture = false;
    captureStatus.textContent = '';
    renderHandoff(null);
  }
  form.append(settingsField('Reference-flow source', source), setupField, refresh, oneOff, captureStatus, reference,
    settingsField('Regionalized method', methods), settingsField('Custom method JSON', custom), reviewField, run, stop);
  source.addEventListener('change', () => {
    invalidateCapture();
    showSource();
    if (source.value === 'setup' && setup.value) capture();
  });
  amount.addEventListener('input', invalidateCapture);
  provider.addEventListener('change', invalidateCapture);
  providerQuery.addEventListener('input', invalidateCapture);
  setup.addEventListener('change', () => {
    renderHandoff(null);
    capture();
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    const rows = selectedRows();
    if (pendingCapture || !handoff || !reviewed.checked || !rows.length) {
      return showMessage('Select and review the reference-flow providers and amounts.', true);
    }
    const payload = { handoff: handoff.id, rows, reviewed: true, probe: readiness, method: methods.value ? Number(methods.value) : null };
    const file = custom.files[0];
    const route = async () => {
      const context = projectContext();
      try {
        if (!file) return await request('workspace/edges', { ...context, ...payload });
        const query = new URLSearchParams({ ...context, ...payload, rows: JSON.stringify(rows), filename: file.name });
        return await readResponse(await fetch(`/api/workspace/edges/upload?${query}`, {
          method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: file,
        }));
      } catch (error) {
        if (error.code === 'edges-unresolved-providers' && handoff?.id === payload.handoff && page.isConnected) {
          await refreshCapturedProviders();
        }
        throw error;
      }
    };
    runAnalysis(route, payload, status, run, stop, job => {
      result.replaceChildren(edgesResults(job.result, { onChange: selection => {
        resultAddress = edgesReportAddress(job.result.output, projectName, selection);
        updateAddress();
      } }));
      resultView.disabled = false;
      if (page.isConnected) {
        selectView('results');
        resultView.focus({ preventScroll: true });
      }
    });
  });
  const readinessBar = node('div', 'edges-readiness', runtime);
  readinessBar.append(check);
  inputs.append(readinessBar, panel('Assessment inputs', form));
  page.append(views, status, inputs, result);
  selectView('setup');
  if (selectedSetup || initial.id) capture(initial);
  check.click();
}

function edgesReportAddress(report, origin, selection = {}) {
  const params = new URLSearchParams({ workspace: 'edges', report, project: origin });
  for (const [key, value] of Object.entries(selection)) if (value != null) params.set(key, value);
  return `?${params}`;
}

function edgesResults(result, options) {
  return panel(`Regionalized results · edges ${result.version}`,
    edgesExplorer({ node, button, settingsField, actionGroup, optionDisclosure, table, download, formatFlowAmount }, result, options));
}

function openClic(review) {
  showClic({
    liveWorkspace, currentProjectIdentity: () => project && JSON.stringify([project.directory, project.identity]), node, workspaceChoices,
    settingsField, settingCheckbox, workspaceField, projectChoice, button, openDatabase, table, panel,
    runAnalysis, request, projectContext, externalLink, inventoryReview, showMessage,
    openDatabaseManager: () => navigate('database-manager'),
  }, review?.result?.workspace === 'CLIC' ? review : undefined);
}

function receiptDetails(receipt, includeDestination = true) {
  const content = node('div');
  const details = node('dl', 'output-metadata');
  for (const [label, value] of [
    ['Destination database', includeDestination && receipt.destination_database],
    ['Technosphere database', receipt.technosphere_database],
    ['Biosphere database', receipt.biosphere_database],
    ['Selected versions', receipt.root_version_ids?.join(', ')],
    ['Included versions', receipt.included_version_ids?.join(', ')],
  ]) {
    if (value) details.append(node('dt', '', label), node('dd', '', value));
  }
  if (details.childElementCount) content.append(details);
  if (receipt.activities?.length) content.append(table(['Activity', 'Role', 'Version', 'License'], receipt.activities.map(item =>
    [item.name, item.role, item.version_id ?? '—', item.license || 'License unavailable'])));
  for (const warning of receipt.conversion_warnings || []) content.append(node('p', 'muted', typeof warning === 'string' ? warning : JSON.stringify(warning)));
  return content;
}

function inventoryReview(job, onReviewChange, clicSummary) {
  const value = job.result;
  const content = node('div');
  const reviewPanel = panel(`${value.workspace || 'Prepared inventory'} · ${value.version}`, content);
  const clic = value.workspace === 'CLIC';
  const matching = clic ? value.existing : null;
  const actionArea = clicSummary?.actions || content;
  const updateReview = next => {
    if (onReviewChange) onReviewChange(next);
    else reviewPanel.replaceWith(inventoryReview(next));
  };
  if (value.receipt) content.append(receiptDetails(value.receipt, !clic));
  if (value.issues?.length) {
    const issues = node('h3', 'empty', `${value.issues.length} unresolved links. Resolve them before publishing.`);
    issues.tabIndex = -1;
    content.append(issues);
    content.append(table(Object.keys(value.issues[0]), value.issues.map(item => Object.values(item))));
    if (clicSummary) actionArea.append(button('View unresolved links', () => {
      clicSummary.details.open = true;
      issues.focus();
    }));
  }
  if (value.existing) {
    const destination = value.publishedDatabase || value.existing;
    const open = button(value.publishedDatabase ? 'Open published inventory' : 'Open matching import',
      () => openDatabase(destination), clic ? 'primary-button' : 'quiet-button');
    if (clic) open.dataset.clicReviewAction = '';
    if (matching) {
      const completed = node('div', 'graph-controls clic-publication', node('p', 'muted',
        value.publishedDatabase ? `Published as ${destination}.` : `Matching import: ${matching}.`));
      completed.append(open);
      actionArea.append(completed);
    } else content.append(open);
  }
  if (value.databases?.length && !value.issues?.length && !value.backgroundChanged) {
    const form = node('form', 'project-form');
    const names = value.databases.map((database, index) => {
      const field = node('input');
      if (!matching) {
        field.value = value.databases.length === 1 ? value.suggestion || database.name : database.name;
        if (value.existing && field.value === value.existing) field.value += ' copy';
      }
      field.required = true;
      if (clicSummary) field.addEventListener('input', clicSummary.updateDestination);
      form.append(settingsField(matching ? 'New copy database name' : clic ? 'Destination database' :
        `${database.activities ?? ''} Activities · Database ${index + 1}`, field));
      return field;
    });
    const publish = node('button', 'primary-button', matching ? 'Publish copy' : 'Publish reviewed inventory');
    if (clic && !matching) publish.dataset.clicReviewAction = '';
    publish.type = 'submit';
    form.append(publish);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (publish.disabled) return;
      let published = false;
      publish.disabled = true;
      try {
        const data = await request('workspace/publish', { ...projectContext(), id: job.id, names: names.map(field => field.value),
          ...(matching ? { copy_of: matching } : {}) });
        published = true;
        project = data.project;
        projectChannel.postMessage('published-inventory');
        if (clic) updateReview({ ...job, result: { ...value, existing: matching || data.databases[0],
          publishedDatabase: data.databases[0] } });
        showMessage(`Published ${data.databases.join(', ')}.`);
        navigate('outputs');
      } catch (error) {
        showMessage(error.message, true);
        if (error.code === 'clic-background-changed') {
          updateReview({ ...job, result: { ...value, backgroundChanged: true } });
        } else if (error.code === 'clic-inventory-already-published') {
          try {
            const current = await request(`job?id=${encodeURIComponent(job.id)}`);
            if (reviewPanel.isConnected && current.result) updateReview(current);
          } catch (refreshError) { showMessage(refreshError.message, true); }
        }
      } finally {
        publish.disabled = clic && published;
      }
    });
    if (matching) {
      const copy = node('details', 'clic-publication-copy', node('summary', '', 'Publish a separate copy'));
      copy.append(form);
      if (clicSummary) copy.addEventListener('toggle', clicSummary.updateDestination);
      actionArea.append(copy);
    } else actionArea.append(form);
  }
  return reviewPanel;
}

const workspacePages = {
  edges: params => openEdges(params?.get('setup'), {
    id: params?.get('capture'),
    rows: params?.has('rows') ? params.get('rows').split(',').filter(Boolean).map(Number) : undefined,
  }),
  clic: openClic,
  premise: openPremise,
  shrecc: openShrecc,
  trails: params => openPackage('TRAILS', packageLink(params)),
  pathways: params => openPackage('Pathways', packageLink(params)),
};

function packageLink(params) {
  return { output: params?.get('output') || undefined, setup: params?.get('setup') || undefined,
    referenceId: params?.get('reference') || undefined,
    inspection: params?.get('inspection') || undefined,
    release: params?.get('release') || undefined };
}

function workspacePage(title, subtitle, route, options = {}, resourceName = route && title) {
  ++viewSequence;
  currentView = 'workspaces';
  markNavigation('workspaces', route);
  if (route) {
    const params = new URLSearchParams({ workspace: route });
    for (const [key, value] of Object.entries(options)) if (value != null) params.set(key, value);
    history.replaceState(null, '', `?${params}`);
  } else history.replaceState(null, '', location.pathname);
  const header = heading(title, subtitle, { label: 'Workspaces', action: () => navigate('workspaces') });
  header.classList.add('workspace-heading');
  if (route && Object.hasOwn(workspacePages, route)) {
    const icon = node('img', 'workspace-title-icon');
    icon.alt = '';
    icon.src = `/icons/${route}.${route === 'clic' ? 'svg' : 'png'}`;
    header.querySelector('h1').prepend(icon);
  }
  view.replaceChildren(header);
  view.scrollTo(0, 0);
  if (resourceName) {
    const resources = node('nav', 'workspace-resources');
    resources.setAttribute('aria-label', 'Workspace resources');
    resources.hidden = true;
    view.append(resources);
    showWorkspaceResources(resources, resourceName);
  }
  view.setAttribute('aria-busy', 'false');
  return viewSequence;
}

async function showWorkspaceResources(resources, name) {
  const status = node('span', 'muted');
  status.setAttribute('role', 'status');
  try {
    const { workspaces } = await request('workspaces');
    const item = workspaces.find(workspace => workspace.name === name);
    if (!resources.isConnected || !item) return;
    const version = item.installed ? `Installed version ${item.installed}` : `${item.reference_version} · Package unavailable locally`;
    resources.append(workspaceLinks(item), node('span', 'muted', version), status);
    resources.hidden = false;
    if (!item.installed) return;

    status.textContent = 'Checking for updates…';
    const query = new URLSearchParams({ name });
    while (resources.isConnected) {
      const update = await request(`workspace/update?${query}`);
      if (!resources.isConnected) return;
      if (update.state !== 'checking') {
        status.textContent = {
          failed: 'Could not check for updates. Reopen the workspace to retry.',
          disabled: 'Automatic update checks are disabled.',
          unavailable: 'Installed package unavailable.',
        }[update.state] || 'No newer release found.';
        if (update.release) status.replaceChildren(externalLink(`Update available · ${update.release.version}`, update.release.url));
        return;
      }
      await new Promise(resolve => setTimeout(resolve, 400));
    }
  } catch {
    status.textContent = 'Could not load workspace resources. Reopen the workspace to retry.';
    if (resources.isConnected && resources.hidden) {
      resources.append(status);
      resources.hidden = false;
    }
  }
}

function liveWorkspace(title, subtitle, route, options = {}, replace = Object.values(options).some(Boolean)) {
  const scope = JSON.stringify([project.directory, project.identity, route]);
  const saved = workspaceViews.get(scope);
  workspacePage(title, subtitle, route, options);
  if (saved && !replace) {
    history.replaceState(null, '', saved.address);
    view.append(saved.page);
    for (const field of saved.page.querySelectorAll('select[data-project-choices]')) updateProjectChoices(field);
    saved.page.dispatchEvent(new Event('workspace-resume'));
    return { page: saved.page, restored: true, state: saved };
  }
  const page = node('div', 'results-stack');
  page.dataset.workspacePage = route;
  view.append(page);
  if (route !== 'edges') {
    const controls = node('div', 'graph-controls workspace-runtime');
    const status = node('span', 'muted');
    status.setAttribute('role', 'status');
    const stop = button('Cancel check', () => {});
    stop.disabled = true;
    const check = button('Check runtime', () => runAnalysis('workspace/probe', { tool: route }, status, check, stop, job => {
      status.textContent = [`${title} ${job.result.version}`, job.result.runtime_note].filter(Boolean).join(' · ');
    }));
    controls.append(status, check, stop);
    page.append(controls);
  }
  const state = { page, address: location.search };
  workspaceViews.set(scope, state);
  return { page, restored: false, state };
}

function workspaceColumns(inputs, results) {
  const columns = node('div', 'workspace-columns');
  for (const [label, contents] of [['Workspace inputs', inputs], ['Workspace status and results', results]]) {
    const column = node('section', 'results-stack');
    column.setAttribute('aria-label', label);
    column.append(...contents);
    columns.append(column);
  }
  return columns;
}

function projectChoice(parent, label, source, placeholder) {
  const field = node('select');
  field.dataset.projectChoices = source;
  field.dataset.placeholder = placeholder;
  parent.append(settingsField(label, field));
  updateProjectChoices(field);
  return field;
}

function updateProjectChoices(field) {
  const source = field.dataset.projectChoices;
  const names = source === 'setup' ? project.setups : project.databases
    .filter(database => source === 'database' || source === 'sqlite' && database.backend === 'sqlite' ||
      source === 'premise' && database.workspace === 'Premise').map(database => database.name);
  const signature = JSON.stringify(names);
  if (signature === field.dataset.choices) return;
  const selected = field.value;
  field.replaceChildren(new Option(field.dataset.placeholder, ''), ...names.map(name => new Option(name, name)));
  if (names.includes(selected)) field.value = selected;
  field.dataset.choices = signature;
}

function workspaceField(form, label, value = '', type = 'text') {
  const field = node('input');
  field.type = type;
  if (type === 'checkbox') field.checked = Boolean(value);
  else field.value = value;
  form.append(settingsField(label, field));
  return field;
}

function workspaceChoices(form, label, choices, value) {
  const select = node('select');
  for (const choice of choices) {
    const [key, optionLabel] = Array.isArray(choice) ? choice : [choice, choice];
    const option = node('option', '', optionLabel);
    option.value = key;
    select.append(option);
  }
  if (value !== undefined) select.value = value;
  form.append(settingsField(label, select));
  return select;
}

function workspaceMulti(form, label, choices, display = String) {
  const select = node('select');
  select.multiple = true;
  select.size = Math.min(6, Math.max(2, choices.length));
  choices.forEach((value, index) => {
    const option = node('option', '', display(value));
    option.value = index;
    select.append(option);
  });
  form.append(settingsField(label, select));
  return { select, values: () => [...select.selectedOptions].map(option => choices[Number(option.value)]) };
}

function workspaceRunner(form, label) {
  const run = node('button', 'primary-button', label);
  run.type = 'submit';
  const stop = button('Stop', () => {}, 'quiet-button');
  stop.type = 'button';
  stop.disabled = true;
  const status = node('p', 'muted');
  status.setAttribute('role', 'status');
  const actions = node('div', 'workspace-task-actions', run);
  actions.append(stop, status);
  form.append(actions);
  return { run, stop, status };
}

async function workspaceUpload(route, query, file) {
  return readResponse(await fetch(`/api/${route}?${new URLSearchParams({ ...projectContext(), ...query })}`, {
    method: 'POST', headers: { Authorization: `Bearer ${token || ''}`, 'Content-Type': 'application/octet-stream' }, body: file,
  }));
}

function renderWorkspaceJob(job) {
  const result = job.result;
  if (result.databases || result.receipt) return inventoryReview(job);
  if (result.results) return edgesResults(result);
  if (result.packageKind) return panel(`${result.packageKind} package`, [
    packageSummary(result.summary), button(`Open in ${result.packageKind}`, () =>
      openPackage(result.packageKind, { output: result.output, release: result.release })),
    outputDownload(result.output, `${result.packageKind.toLowerCase()}.zip`),
  ]);
  if (result.tables) return workspaceTables(result);
  if (result.inspection) return panel('Inspected package', [
    packageSummary(result.summary), button(`Open in ${result.route_to || result.summary.kind}`,
      () => openPackage(result.route_to || result.summary.kind, { inspection: job.id, release: result.release })),
  ]);
  return panel(job.setup, node('p', 'muted', result.runtime_note || `Tool version ${result.version || 'unavailable'}`));
}

function openPremise() {
  const { page, restored } = liveWorkspace('Premise', 'Future inventories and scenario packages', 'premise');
  if (restored) return;
  const form = node('form', 'project-form');
  const source = projectChoice(form, 'Source database', 'database', 'Choose a source database');
  const bio = projectChoice(form, 'Biosphere', 'database', 'Choose a biosphere database');
  const release = workspaceField(form, 'ecoinvent release', '3.11');
  const system = workspaceChoices(form, 'System model', ['cutoff', 'consequential', 'EN15804']);
  const model = workspaceField(form, 'IAM model', 'remind');
  const pathway = workspaceField(form, 'IAM pathway');
  const iamFolder = workspaceField(form, 'IAM data folder (optional)');
  const years = workspaceField(form, 'Inventory years', '2050');
  const sectors = workspaceField(form, 'Transformations (all when empty)');
  const type = workspaceChoices(form, 'Output', [['database', 'Brightway database'], ['trails', 'TRAILS package'], ['pathways', 'Pathways package']]);
  const { run, stop, status } = workspaceRunner(form, 'Prepare scenario');
  const results = node('div', 'results-stack');
  const copyReview = node('div', 'results-stack');
  form.addEventListener('submit', event => {
    event.preventDefault();
    runAnalysis('workspace/premise', { operation: type.value, source: source.value, biosphere: bio.value,
      source_version: release.value, system_model: system.value, model: model.value, pathway: pathway.value,
      iam_folder: iamFolder.value, years: years.value, sectors: sectors.value }, status, run, stop,
    job => results.replaceChildren(renderWorkspaceJob(job)));
  });
  page.append(workspaceColumns([panel('Build options', form), premiseCopyForm(copyReview)], [status, results, copyReview]));
}

function premiseCopyForm(result) {
  const form = node('form', 'project-form');
  const setup = projectChoice(form, 'Source calculation setup', 'setup', 'Choose a calculation setup');
  const target = projectChoice(form, 'Published Premise background', 'premise', 'Choose a published scenario');
  const review = node('button', 'quiet-button', 'Review replacement providers');
  review.type = 'submit';
  form.append(review);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const sequence = viewSequence;
    review.disabled = true;
    try {
      const copy = await request('workspace/setup-copy', { ...projectContext(), operation: 'review', setup: setup.value, target: target.value });
      if (sequence !== viewSequence) return;
      const commit = node('form', 'project-form');
      const name = workspaceField(commit, 'New calculation setup name', copy.name);
      const providers = copy.rows.map(row => {
        const original = node('div');
        const select = workspaceChoices(original, `Row ${row.index} · ${row.label}`, row.options.map((option, index) =>
          [index, `${option.label}${option.originalBackground ? ' · uses original background' : ''}`]), row.selected);
        const custom = workspaceField(original, 'Explicit replacement (database/code)');
        if (row.options.length < 2) original.append(node('p', 'muted', 'No matching provider in this scenario.'));
        else if (row.options.length > 2) original.append(node('p', 'muted', 'Multiple providers match. Choose the intended provider.'));
        commit.append(original);
        return () => custom.value.trim() ? custom.value.trim().split(/\/(.*)/s).slice(0, 2) : row.options[Number(select.value)].key;
      });
      const accept = workspaceField(commit, 'Allow remaining links to the original background', false, 'checkbox');
      const save = node('button', 'primary-button', 'Save copied setup');
      save.type = 'submit';
      commit.append(save);
      commit.addEventListener('submit', async submit => {
        submit.preventDefault();
        save.disabled = true;
        try {
          await request('workspace/setup-copy', { ...projectContext(), operation: 'copy', id: copy.id, name: name.value,
            providers: providers.map(provider => provider()), acceptOriginal: accept.checked });
          project = await request('project');
          if (sequence === viewSequence) openSetup(name.value);
        } catch (error) { showMessage(error.message, true); }
        finally { save.disabled = false; }
      });
      result.replaceChildren(commit);
    } catch (error) { showMessage(error.message, true); }
    finally { review.disabled = false; }
  });
  return panel('Copy a calculation setup to a scenario', form);
}

function packageSummary(summary) {
  return table(['Models', 'Pathways', 'Inventory years'], [[summary.models.join(', '),
    summary.pathways.join(', '), summary.years.join(', ')]]);
}

function pathwaysOutput(result, id, initial, originProject = project.project) {
  const failure = node('p', 'muted');
  failure.setAttribute('role', 'status');
  let pending = Promise.resolve();
  const saveChart = id ? state => {
    pending = pending.catch(() => {}).then(() => {
      const context = projectContext();
      if (context.project === originProject) return request('workspace/pathways/chart', { ...context, id, state });
    });
    pending.then(() => { failure.textContent = ''; }, error => { failure.textContent = error.message; });
  } : undefined;
  const content = pathwaysResults(result, { node, button, field: settingsField, panel, table, download: outputDownload,
    resultTable: workspaceTables, initial, saveChart });
  content.append(failure);
  return content;
}

async function openPackage(kind, initial = {}) {
  const tool = kind.toLowerCase();
  const output = initial.output;
  const inspection = initial.inspection;
  const setup = initial.reference?.setup || initial.setup;
  const referenceId = tool === 'trails' ? initial.reference?.id || initial.referenceId : undefined;
  const subtitle = tool === 'trails' ? 'Time-resolved inventory assessment' : 'Multi-pathway assessment';
  const context = projectContext();
  const { page, restored, state } = liveWorkspace(kind, subtitle, tool,
    { output, setup, reference: referenceId, inspection, project: output || setup || referenceId || inspection ? context.project : undefined,
      release: output || inspection ? initial.release : undefined }, Boolean(output || setup || referenceId || inspection));
  if (restored) return;
  const capturedFlow = node('p', 'muted', 'Opening captured reference flow…');
  let selectedReference = initial.reference;
  if (referenceId && !selectedReference) {
    page.append(capturedFlow);
    try {
      const query = new URLSearchParams({ ...context, id: referenceId });
      selectedReference = await request(`workspace/trails/reference?${query}`);
    } catch (error) {
      capturedFlow.replaceWith(panel('Captured reference flow', node('p', 'empty', error.message),
        button('Choose a reference flow', () => openPackage(kind, { setup, output, inspection, release: initial.release }))));
      return;
    }
  }
  const selection = {
    setup,
    reference: null,
    select(source, reference) {
      this.setup = source;
      this.reference = reference;
      capturedFlow.textContent = reference ? ['Captured reference flow', `${reference.amount} ${reference.unit}`.trim(),
        reference['reference product'], reference.name !== reference['reference product'] ? reference.name : '', reference.location]
        .filter(Boolean).join(' · ') : '';
      capturedFlow.hidden = !reference;
      const params = new URLSearchParams(state.address);
      for (const [key, value] of Object.entries({ setup: source, reference: reference?.id,
        project: source || reference || output || inspection ? context.project : undefined })) {
        if (value) params.set(key, value);
        else params.delete(key);
      }
      state.address = `?${params}`;
      if (page.isConnected) history.replaceState(null, '', state.address);
    },
  };
  selection.select(selectedReference?.setup || setup, selectedReference);
  const form = node('form', 'project-form');
  const file = workspaceField(form, 'Scenario inventory ZIP', '', 'file');
  file.accept = '.zip,application/zip';
  const local = workspaceField(form, 'Local package path (folder, ZIP or datapackage.json)');
  const version = workspaceField(form, 'ecoinvent release for LCIA', initial.release || (tool === 'pathways' ? '3.11' : '3.12'));
  const { run, stop, status } = workspaceRunner(form, 'Inspect package');
  const result = node('div', 'results-stack');
  const assessment = node('div', 'results-stack');
  const pathways = tool === 'pathways';
  const setupArea = node('section', 'results-stack');
  const resultsArea = node('section', 'results-stack');
  const packageInput = node('details', 'pathways-disclosure pathways-package-input');
  const completedResults = node('div', 'results-stack');
  const attempts = node('div', 'results-stack');
  const workspaceTabs = node('div', 'task-choices pathways-workspace-tabs');
  workspaceTabs.setAttribute('role', 'group');
  workspaceTabs.setAttribute('aria-label', 'Pathways views');
  const showPathways = active => {
    setupTab.setAttribute('aria-pressed', active === 'setup');
    resultsTab.setAttribute('aria-pressed', active === 'results');
    setupArea.hidden = active !== 'setup';
    resultsArea.hidden = active !== 'results';
  };
  const setupTab = button('Setup', () => showPathways('setup'));
  const resultsTab = button('Results', () => showPathways('results'));
  resultsTab.disabled = true;
  workspaceTabs.append(setupTab, resultsTab);
  resultsArea.append(attempts, completedResults);
  const reset = () => {
    result.replaceChildren();
    assessment.replaceChildren();
  };
  const inspect = () => {
    const values = { tool, release: version.value, output, inspection, local: local.value.trim() };
    const route = file.files.length ? () => workspaceUpload('workspace/package/upload',
      { tool, release: version.value, filename: file.files[0].name }, file.files[0]) : 'workspace/package';
    reset();
    runAnalysis(route, values, status, run, stop, job => {
      if (job.result.route_to) result.replaceChildren(renderWorkspaceJob(job));
      else if (pathways) {
        packageInput.open = false;
        const runAssessment = (values, progress, start, cancel) =>
          runAnalysis('workspace/package/run', values, progress, start, cancel, completed => {
            const report = completed.result;
            const content = pathwaysOutput(report, report.output, {}, context.project);
            if (report.assessment.status === 'complete') {
              attempts.replaceChildren();
              completedResults.replaceChildren(content);
            } else if (completedResults.childElementCount) {
              const disclosure = node('details', 'pathways-disclosure');
              disclosure.open = report.assessment.status === 'unsuccessful';
              disclosure.append(node('summary', '', report.assessment.status === 'partial' ? 'Latest attempt · partial results' :
                'Latest attempt · no computed results'), content);
              attempts.replaceChildren(disclosure, node('p', 'muted', 'Last completed assessment'));
            } else attempts.replaceChildren(content);
            progress.textContent = report.assessment.status === 'complete' ? 'Complete' : 'See the assessment outcome in Results.';
            resultsTab.disabled = false;
            showPathways('results');
            resultsTab.focus();
          });
        const summary = document.createElement('details');
        summary.className = 'pathways-disclosure';
        const label = job.result.packageLabel || 'Inspected package';
        summary.append(node('summary', '', `${label} · ecoinvent ${job.result.release} · Pathways ${job.result.version}`),
          packageSummary(job.result.summary));
        result.replaceChildren(summary);
        assessment.replaceChildren(pathwaysSetup(job, {
          node, button, field: settingsField, panel, table, runner: workspaceRunner, runAssessment,
        }));
      } else {
        const assessmentOutput = node('div', 'results-stack');
        assessment.replaceChildren(packageAssessment(job, selection, assessmentOutput));
        result.replaceChildren(panel(`${kind} package · ${job.result.version}`, packageSummary(job.result.summary)),
          assessmentOutput);
      }
    });
  };
  file.addEventListener('change', reset);
  version.addEventListener('change', reset);
  local.addEventListener('change', reset);
  form.addEventListener('submit', event => { event.preventDefault(); inspect(); });
  if (pathways) {
    packageInput.open = true;
    packageInput.append(node('summary', '', 'Inventory package'), form);
    setupArea.append(packageInput, result, assessment);
    page.append(workspaceTabs, setupArea, resultsArea);
    showPathways('setup');
  } else page.append(workspaceColumns([capturedFlow, panel('Inventory package', form), assessment], [status, result]));
  if (output || inspection) {
    if (page.isConnected) inspect();
    else page.addEventListener('workspace-resume', inspect, { once: true });
  }
}

function packageAssessment(job, selection, output) {
  const { summary, methods } = job.result;
  const form = node('form', 'project-form');
  const chosen = workspaceMulti(form, 'Impact categories', methods, value => Array.isArray(value) ? value.join(' · ') : String(value));
  const results = node('div', 'results-stack');
  const inputs = trailInputs(form, summary, selection);
  const { run, stop, status } = workspaceRunner(form, 'Run assessment');
  output.append(status, results);
  form.addEventListener('submit', event => {
    event.preventDefault();
    let options;
    try { options = inputs(); }
    catch (error) { status.textContent = error.message; return; }
    runAnalysis('workspace/package/run', { inspection: job.id, ...options, methods: chosen.values() }, status, run, stop,
      completed => results.replaceChildren(renderWorkspaceJob(completed)));
  });
  return panel('Assessment inputs', form);
}

function trailInputs(form, summary, selection) {
  let reference = selection.reference;
  const year = workspaceChoices(form, 'Start year', summary.years);
  const filter = workspaceField(form, 'Search package providers');
  filter.type = 'search';
  const provider = workspaceChoices(form, 'Provider from package', []);
  const amount = workspaceField(form, 'Reference amount', '1', 'number');
  amount.step = 'any';
  amount.required = true;
  const choices = node('div', 'project-form');
  choices.hidden = Boolean(reference);
  const setup = projectChoice(choices, 'Capture a reference flow from a calculation setup', 'setup', 'Choose a calculation setup');
  if (selection.setup) setup.value = selection.setup;
  const demand = workspaceChoices(choices, 'Reference flow', []);
  form.append(choices);
  const review = workspaceField(form, 'Confirm package provider for the captured flow', false, 'checkbox');
  const referenceLabel = node('p', 'muted');
  form.append(referenceLabel);
  const previous = new Map();
  let version;
  let revision = 0;
  const renderProviders = () => {
    const options = summary.providers[year.value] || [];
    const query = filter.value.trim().toLocaleLowerCase();
    provider.replaceChildren(node('option', '', 'Choose provider'));
    provider.firstElementChild.value = '';
    const matches = [];
    for (const item of options) {
      const label = [item.name, item['reference product'], item.location, item.unit].join(' · ');
      if (!label.toLocaleLowerCase().includes(query)) continue;
      const choice = node('option', '', label);
      choice.value = item.index;
      provider.append(choice);
      if (reference && ['name', 'reference product', 'location', 'unit'].every(key => reference[key] === item[key])) matches.push(choice.value);
    }
    const remembered = previous.get(year.value);
    if (remembered && [...provider.options].some(option => option.value === remembered)) provider.value = remembered;
    else if (matches.length === 1) provider.value = matches[0];
  };
  const showReference = (captured, source) => {
    reference = captured;
    selection.select(source, captured);
    referenceLabel.textContent = captured?.label || '';
    review.disabled = !captured;
    review.checked = false;
    amount.value = captured?.amount ?? 1;
    previous.clear();
    renderProviders();
  };
  const readReference = async () => {
    const current = ++revision;
    const source = setup.value;
    showReference(null, source);
    if (!demand.value) return;
    const [row, entry] = demand.value.split(',').map(Number);
    try {
      const response = await request('workspace/trails/reference', { ...projectContext(), setup: source, version, row, entry });
      if (current === revision) showReference(response, source);
    } catch (error) { if (current === revision) showMessage(error.message, true); }
  };
  const readDemands = async () => {
    const current = ++revision;
    const source = setup.value;
    showReference(null, source);
    demand.replaceChildren(node('option', '', 'Choose an individual reference flow'));
    demand.firstElementChild.value = '';
    if (!source) return;
    try {
      const model = await request(`calculation/setup?name=${encodeURIComponent(source)}`);
      if (current !== revision) return;
      version = model.version;
      model.demands.forEach((item, row) => {
        if (!item.active) return;
        item.entries.forEach((flow, entry) => {
          if (!flow.id) return;
          const choice = node('option', '', `Row ${row + 1} · ${flow.amount} ${flow.unit || ''} · ${flow.name || flow.code}`);
          choice.value = `${row},${entry}`;
          demand.append(choice);
        });
      });
    } catch (error) { if (current === revision) showMessage(error.message, true); }
  };
  choices.append(button('Refresh reference flows', readDemands));
  if (reference) {
    showReference(reference, reference.setup);
    form.append(button('Choose another reference flow', event => {
      event.currentTarget.remove();
      choices.hidden = false;
      readDemands();
      setup.focus();
    }));
  } else readDemands();
  year.addEventListener('change', () => { review.checked = false; renderProviders(); });
  filter.addEventListener('input', renderProviders);
  provider.addEventListener('change', () => { previous.set(year.value, provider.value); review.checked = false; });
  setup.addEventListener('change', readDemands);
  demand.addEventListener('change', readReference);
  return () => {
    if (demand.value && !reference) throw new Error('Capture the selected reference flow before running the assessment.');
    return { year: Number(year.value), provider: provider.value, amount: amount.valueAsNumber, reference: reference?.id,
      reviewed: review.checked };
  };
}

async function openShrecc() {
  const { page, restored } = liveWorkspace('SHRECC', 'Hourly electricity and inventory models', 'shrecc');
  if (restored) return;
  const form = node('form', 'project-form');
  const background = projectChoice(form, 'Brightway background', 'database', 'Choose a Brightway background');
  const source = workspaceChoices(form, 'Electricity data source', [['energy_charts', 'Energy Charts'], ['tyndp', 'TYNDP']]);
  const years = workspaceField(form, 'Years');
  const countries = workspaceField(form, 'Countries (ISO codes)', 'CH');
  const prospective = node('div', 'project-form');
  const scenario = workspaceField(prospective, 'TYNDP scenario');
  const climate = workspaceField(prospective, 'TYNDP climate year');
  const iam = workspaceField(prospective, 'TYNDP IAM mapping', 'remind-eu');
  form.append(prospective);
  const toggleSource = () => { prospective.hidden = source.value !== 'tyndp'; };
  source.addEventListener('change', toggleSource);
  toggleSource();
  const start = workspaceField(form, 'Start timestamp (optional)');
  const end = workspaceField(form, 'End timestamp (optional)');
  const weighting = workspaceChoices(form, 'Consumption weighting', ['flat', 'national_demand']);
  const profile = workspaceField(form, 'Custom profile CSV (time, weight)', '', 'file');
  profile.accept = '.csv,text/csv';
  const dataDir = workspaceField(form, 'Local source data directory (optional)');
  const network = workspaceField(form, 'Include network infrastructure', true, 'checkbox');
  const type = workspaceChoices(form, 'Output', [['hourly', 'Hourly impacts'], ['annual', 'Annual inventory'], ['monthly', 'Monthly inventory']]);
  const methodForm = node('div');
  form.append(methodForm);
  const { run, stop, status } = workspaceRunner(form, 'Run SHRECC');
  const results = node('div', 'results-stack');
  page.append(workspaceColumns([panel('Electricity profile and background', form)], [status, results]));
  run.disabled = true;
  try {
    const { categories } = await request('impact-categories');
    const methods = workspaceMulti(methodForm, 'Project impact categories', categories.map(item => item.name),
      value => value.join(' · '));
    const toggleType = () => { methodForm.hidden = type.value !== 'hourly'; };
    type.addEventListener('change', toggleType);
    toggleType();
    form.addEventListener('submit', event => {
      event.preventDefault();
      const options = { operation: type.value === 'hourly' ? 'hourly' : 'database', resolution: type.value === 'monthly' ? 'monthly' : 'annual',
        background: background.value, source: source.value, years: years.value, countries: countries.value,
        scenario: scenario.value, climate_year: climate.value, iam: iam.value, start: start.value, end: end.value,
        weighting: weighting.value, data_dir: dataDir.value, network: network.checked, methods: methods.values() };
      const route = profile.files.length ? () => workspaceUpload('workspace/shrecc/profile', { options: JSON.stringify(options) }, profile.files[0]) : 'workspace/shrecc';
      runAnalysis(route, options, status, run, stop, job => results.replaceChildren(renderWorkspaceJob(job)));
    });
    run.disabled = false;
  } catch (error) { status.textContent = error.message; }
}

function outputDownload(id, filename) {
  return button(`Download ${filename}`, async () => {
    try {
      const query = new URLSearchParams({ ...projectContext(), id });
      const response = await fetch(`/api/output/file?${query}`, { headers: { Authorization: `Bearer ${token || ''}` } });
      if (!response.ok) await readResponse(response);
      downloadBlob(filename, await response.blob());
    } catch (error) { showMessage(error.message, true); }
  }, 'quiet-button');
}

function workspaceTables(result) {
  const content = node('div', 'results-stack');
  if (result.assessed) content.append(node('p', '', result.assessed));
  if (result.reference) content.append(node('p', 'muted', result.reference));
  if (result.basis) content.append(node('p', 'muted', `Impact per ${result.basis}`));
  if (result.units && Object.keys(result.units).length) content.append(table(['Impact category', 'Unit'], Object.entries(result.units)));
  if (result.parquetOutput) content.append(outputDownload(result.parquetOutput, 'pathways-results.parquet'));
  for (const item of result.tables || []) {
    const rows = node('div');
    const pageSize = 50;
    let page = 0;
    const previous = button('Previous rows', () => { page -= 1; render(); });
    const next = button('Next rows', () => { page += 1; render(); });
    const count = node('p', 'muted');
    const render = () => {
      const start = page * pageSize;
      rows.replaceChildren(item.rows.length ? table(item.columns, item.rows.slice(start, start + pageSize)) : node('p', 'empty', 'No reported values.'));
      count.textContent = item.rows.length ? `${(start + 1).toLocaleString()}–${Math.min(start + pageSize, item.rows.length).toLocaleString()} of ${item.rows.length.toLocaleString()} rows` : '';
      previous.disabled = page === 0;
      next.disabled = start + pageSize >= item.rows.length;
    };
    render();
    content.append(panel(item.title, [rows, count, previous, next]));
  }
  return content;
}

const sampleYears = [2030, 2040, 2050];
const sampleFlow = '1 kWh · Electricity supply · Switzerland';
const sampleDatasets = [
  ['Photovoltaic module production', '1.2', 'Photovoltaic module, 1 m²'],
  ['Wind turbine manufacturing', '0.9', 'Onshore wind turbine, 1 unit'],
  ['Lithium-ion battery production', '1.0', 'Battery pack, 1 kWh capacity'],
];
const sampleOutputs = [
  ['Swiss electricity baseline', 'Activity Browser', 'Result', '1.0'],
  ['Water scarcity match audit', 'edges', 'Result', '1.0'],
  ['Electricity transition', 'Premise', 'Scenario package', '0.1'],
  ['Electricity supply over time', 'TRAILS', 'Result', '1.0'],
  ['Photovoltaic module production', 'CLIC', 'External inventory', '1.2'],
  ['Swiss hourly electricity impacts', 'SHRECC', 'Result', '1.0'],
  ['European electricity scenario comparison', 'Pathways', 'Result', '1.0'],
];
let stagedSamples = new Map();

function sampleFacts(title, entries, actions = []) {
  const facts = node('dl', 'output-metadata sample-facts');
  entries.forEach(([name, value]) => facts.append(node('dt', '', name), node('dd', '', value)));
  return panel(title, [facts, ...actions]);
}

function openSample(workspace, values = {}) {
  workspacePage(workspace === 'Activity Browser' ? 'Swiss electricity baseline' : workspace, 'Sample data', null, {}, workspace);
  const saved = sampleViews.get(workspace);
  const handoff = values.years || values.reference || (workspace === 'CLIC' && values.dataset);
  if (saved && !handoff) {
    view.append(saved);
    return;
  }
  const split = node('div', 'overview-panels');
  sampleViews.set(workspace, split);
  view.append(split);
  const stageScope = `${project.directory}|${project.project}`;
  if (workspace === 'Activity Browser') {
    split.append(sampleFacts('Calculation setup', [['Reference flow', sampleFlow], ['Impact category', 'Climate change']], [
      button('Set as Hub reference flow', () => setHubReference(sampleFlow, 'Swiss electricity baseline', true)),
      button('Open in edges', () => openSample('edges', { reference: sampleFlow })),
    ]), sampleFacts('Baseline result', [['Reference flow used', sampleFlow], ['Climate change', '0.087 kg CO₂-eq.']]));
    return;
  }
  if (workspace === 'BrightPath') {
    split.append(sampleFacts('Conversion setup', [['Source inventory', 'Electricity foreground.xlsx'], ['Source format', 'Brightway Excel'],
      ['Target format', 'SimaPro CSV'], ['Background', 'ecoinvent 3.12 cut-off']]),
    sampleFacts('Output to review', [['Converted file', 'Electricity foreground.csv'],
      ['Validation', 'Flow mappings, units, and background links']]));
    return;
  }
  if (workspace === 'Regioinvent') {
    split.append(sampleFacts('Regionalization setup', [['Project database', 'ecoinvent 3.12 cut-off'],
      ['Trade data', 'BACI trade database'], ['Trade coverage cutoff', '75%']]),
    sampleFacts('Brightway outputs', [['Inventories', 'Spatialized ecoinvent and a trade-linked Regioinvent database'],
      ['Impact assessment', 'Regionalized impact categories for spatialized elementary flows']]));
    return;
  }
  if (workspace === 'Premise') {
    const years = node('div', 'project-form');
    const options = sampleYears.map(year => {
      const [label, field] = settingCheckbox(String(year), true);
      years.append(label);
      return field;
    });
    const selected = () => sampleYears.filter((year, index) => options[index].checked);
    const yearsLabel = node('p', 'muted', selected().join(', '));
    const handoff = button('Open in TRAILS', () => openSample('TRAILS', { years: selected() }), 'primary-button');
    years.addEventListener('change', () => {
      yearsLabel.textContent = selected().join(', ') || 'Select an inventory year.';
      handoff.disabled = !selected().length;
    });
    split.append(sampleFacts('Scenario setup', [['Baseline', 'Sample background inventory'], ['IAM model and pathway', 'REMIND · SSP2–Base']], [years]),
      sampleFacts('Output package', [['Package', 'Electricity transition'], ['Version', '0.1'], ['Inventory years', yearsLabel]], [handoff]));
    return;
  }
  if (workspace === 'TRAILS') {
    const form = node('div', 'project-form');
    const years = values.years || sampleYears;
    const lastYear = saved?.querySelector('select')?.value;
    const retainedYear = years.find(year => String(year) === lastYear);
    workspaceChoices(form, 'Start year', years, retainedYear);
    const data = [[2030, .061], [2031, .019], [2032, .004]];
    split.append(sampleFacts('Temporal setup', [['Scenario package', 'Electricity transition'],
      ['Inventory years', years.join(', ')]], [form]), sampleFacts('Climate impact by year', [
        ['Reference flow used', sampleFlow], ['Sample result start year', '2030'],
      ], [sampleBars('Impact (kg CO₂-eq.)', data), table(['Year', 'Impact (kg CO₂-eq.)'], data)]));
    return;
  }
  if (workspace === 'edges') {
    const matches = [
      ['Water, river', 'Direct', '0.032', 'Thermal generation in CH · 0.004 m³ × CH factor of 8'],
      ['Water, groundwater', 'Geographic fallback', '0.010', 'Fuel production in RER · 0.002 m³ × aggregate factor of 5'],
      ['Water, unspecified', 'Unmatched', '—', 'Upstream supplier · No characterization factor assigned'],
    ];
    const control = node('div', 'project-form');
    const filter = workspaceChoices(control, 'Match status', ['', ...matches.map(row => row[1])]);
    filter.options[0].textContent = 'All exchanges';
    const audit = node('div');
    const detail = node('p', 'muted');
    const render = () => {
      const rows = matches.filter(row => !filter.value || row[1] === filter.value);
      detail.textContent = rows[0][3];
      audit.replaceChildren(table(['Exchange', 'Match', 'Impact'], rows.map(row => [
        button(row[0], () => { detail.textContent = row[3]; }, 'text-button'), row[1], row[2],
      ])));
    };
    filter.addEventListener('change', render);
    render();
    split.append(sampleFacts('Method setup', [['Reference flow', values.reference || sampleFlow],
      ['Source setup', 'Swiss electricity baseline'], ['Impact category', 'AWARE 2.0 · Country · All water use · Yearly']]),
    sampleFacts('Water scarcity', [['Score', '0.042 m³ deprived water-eq.']], [control, audit, detail]));
    return;
  }
  if (workspace === 'CLIC') {
    const browse = node('div', 'project-form');
    const search = workspaceField(browse, 'Search sample datasets', '', 'search');
    const listing = workspaceChoices(browse, 'Published dataset', []);
    const preview = node('div');
    const render = () => {
      const row = sampleDatasets[Number(listing.value)];
      if (!row || !listing.options.length) {
        preview.replaceChildren(panel('Dataset preview', node('p', 'empty', 'No sample datasets match this search.')));
        return;
      }
      const [name, version, product] = row;
      preview.replaceChildren(sampleFacts('Dataset preview', [['Version', version], ['Reference product', product],
        ['Dependencies', 'Review the linked background inventory']], [
        button('Stage sample dataset', () => {
          const staged = stagedSamples.get(stageScope) || new Map();
          staged.set(name, [name, 'CLIC', 'External inventory', version]);
          stagedSamples.set(stageScope, staged);
          navigate('outputs');
        }),
      ]));
    };
    const filter = () => {
      listing.replaceChildren(...sampleDatasets.flatMap(([name], index) => name.toLowerCase().includes(search.value.trim().toLowerCase()) ?
        [new Option(name, index)] : []));
      if (values.dataset) {
        const index = sampleDatasets.findIndex(row => row[0] === values.dataset);
        if ([...listing.options].some(option => Number(option.value) === index)) listing.value = index;
      }
      render();
    };
    listing.addEventListener('change', render);
    search.addEventListener('input', filter);
    filter();
    split.append(panel('Dataset catalogue', browse), preview);
    return;
  }
  if (workspace === 'SHRECC') {
    const data = [['08:00', 104], ['12:00', 71], ['18:00', 132]];
    split.append(sampleFacts('Electricity consumption', [['Country', 'Switzerland'], ['Sample day', '21 June 2024 (UTC)'],
      ['Data source', 'Energy-Charts · historical'], ['Impact category', 'Climate change']]),
    panel('Hourly climate impact', [sampleBars('g CO₂-eq./kWh', data), table(['Hour (UTC)', 'g CO₂-eq./kWh'], data)]));
    return;
  }
  split.append(sampleFacts('Scenario setup', [['Datapackage', 'Premise · European electricity pathways'],
    ['Region', 'Europe'], ['Sector', 'Electricity'], ['Years', sampleYears.join(', ')], ['Impact category', 'Climate change']]),
  panel('Scenario comparison · Mt CO₂-eq.', table(['Year', 'Baseline', 'Accelerated transition'], [
    [2030, 190, 156], [2040, 150, 94], [2050, 112, 53],
  ])));
}

function sampleBars(label, rows) {
  const list = node('ul', 'sample-bars');
  list.setAttribute('aria-label', label);
  const maximum = Math.max(...rows.map(row => row[1]));
  for (const [name, value] of rows) {
    const row = node('li');
    const meter = node('meter');
    meter.max = maximum;
    meter.value = value;
    meter.setAttribute('aria-label', `${name} · ${label}`);
    row.append(node('span', '', String(name)), meter, node('strong', '', String(value)));
    list.append(row);
  }
  return list;
}

function categorySearchForm(search, apply) {
  const form = node('form', 'filter-bar');
  const query = node('input');
  query.type = 'search';
  query.value = search;
  const submit = node('button', 'quiet-button', 'Search');
  submit.type = 'submit';
  form.append(settingsField('Find impact categories', query), submit);
  form.addEventListener('submit', event => {
    event.preventDefault();
    apply(query.value);
  });
  return form;
}

async function openCategories(sequence, search = '', target = view) {
  const title = heading('Impact categories', project.project);
  title.append(button('New category', () => revealActivityEditor(categoryEditor(), title), 'primary-button'));
  title.append(button('Import and export', () => navigate('impact-files')));
  const form = categorySearchForm(search, query => {
    if (target === view || canLeaveModelPane()) openCategories(nextBrowserView(target), query, target);
  });
  target.replaceChildren(title, form);
  target.setAttribute('aria-busy', 'true');
  try {
    const { categories } = await request(`impact-categories?${new URLSearchParams({ q: search })}`);
    if (!currentBrowserView(target, sequence)) return;
    if (!categories.length) {
      target.append(panel('Categories', node('p', 'empty', 'No Impact Categories match this view.')));
      return;
    }
    const context = projectContext();
    const selection = new Set();
    const selected = () => categories.filter(category => selection.has(category));
    const open = button('Open selected categories', () => {
      if (!canLeaveView()) return;
      const [first, ...others] = selected();
      for (const { name } of others) {
        if (!openViews.has(openViewKey('Impact category', name))) {
          rememberOpenView('Impact category', name, name.join(' › '), () => openCategory(name), 'categories');
        }
      }
      if (first) openCategory(first.name);
    });
    const exportSelected = button('Export selected categories', () => navigate('impact-files', {
      categories: selected().map(item => item.name),
    }));
    let deleting = false;
    const remove = button('Delete selected categories', async () => {
      const names = selected().map(item => item.name);
      const summary = names.slice(0, 8).map(name => name.join(' › '));
      if (names.length > summary.length) summary.push(`…and ${names.length - summary.length} more`);
      if (!window.confirm(`Delete ${names.length} ${names.length === 1 ? 'impact category' : 'impact categories'} and remove them from calculation setups?\n\n${summary.join('\n')}`)) return;
      deleting = true;
      updateActions();
      try {
        const { deleted } = await request('impact-category/manage', { ...context, operation: 'delete-many', names, confirmed: true });
        if (context.project !== project.project || context.revision !== project.revision) return;
        for (const name of names) forgetOpenView('Impact category', name);
        if (currentBrowserView(target, sequence)) {
          await openCategories(nextBrowserView(target), search, target);
          showMessage(`Deleted ${deleted} ${deleted === 1 ? 'impact category' : 'impact categories'}.`);
        }
      } catch (error) { if (currentBrowserView(target, sequence)) showMessage(error.message, true); }
      finally { deleting = false; updateActions(); }
    });
    remove.classList.add('danger-button');
    const actions = tableBatchActions(open, exportSelected, remove);
    const updateActions = () => {
      open.disabled = exportSelected.disabled = remove.disabled = deleting || !selection.size;
      open.setAttribute('aria-label', selection.size ? `Open selected categories (${selection.size})` : 'Open selected categories');
      actions.update(selection.size);
    };
    const listing = node('div');
    const rows = categories.map(category => ({ category, name: category.name.at(-1), unit: category.unit, count: category.count ?? 0 }));
    const columns = [['name', 'Name'], ['unit', 'Unit'], ['count', 'Factors']];
    const expandedBranches = new Map();
    const controls = localTableOptions(columns, {
      title: 'Category table options', filterLabel: 'Filter category column', groupLabel: 'Group categories by',
      groupColumns: [['path', 'Method hierarchy'], ...columns],
    }, render, { group: 'path' });
    function render() {
      const filtered = controls.filterRows(rows);
      const group = controls.group();
      const visible = new Set(controls.visibleColumns().map(([field]) => field));
      const ordered = group === 'path' ? filtered : controls.groupRows(filtered);
      listing.replaceChildren(filtered.length ? categoryTree(ordered, context, selection, selected, updateActions, {
        group, visible, expandedBranches, expanded: Boolean(search) || filtered.length !== rows.length,
      }) : node('p', 'empty', 'No Impact Categories match these column filters.'));
    }
    render();
    target.append(panel('Categories', [controls.details, actions.element, listing]));
    updateActions();
  } catch (error) { if (currentBrowserView(target, sequence)) showMessage(error.message, true); }
  finally { if (currentBrowserView(target, sequence)) target.setAttribute('aria-busy', 'false'); }
}

async function openParameters(sequence, activity) {
  const title = activity ? heading('Parameters', activityDisplayName(activity), { label: 'Activity Details', action: () => openActivity(activity.id) }) :
    heading('Parameters', project.project);
  const context = projectContext(activity || project);
  const columns = [['name', 'Name'], ['group', 'Group'], ['amount', 'Amount'], ['formula', 'Formula'],
    ['uncertaintySummary', 'Uncertainty'], ['comment', 'Comment'], ['database', 'Database']];
  const selection = new Map();
  const content = node('div', 'parameter-tables');
  const controls = localTableOptions(columns, {
    title: 'Parameter table options', filterLabel: 'Filter parameter column', groupLabel: 'Group parameters by',
  }, render, { group: 'group', hidden: ['database'] });
  controls.details.classList.add('parameter-table-options');
  const flows = activity ? null : parameterizedFlowsPanel(sequence, context);
  const keyFor = item => item.scope + '/' + item.id;
  let data = { parameters: [] };
  let deleting = false;
  let latestRequest = 0;
  const remove = button('Delete selected parameters', async () => {
    const selected = [...selection.values()];
    if (!selected.length) return;
    const names = selected.map(item => `${item.name} (${item.group})`);
    if (!window.confirm(`Delete ${selected.length} selected ${selected.length === 1 ? 'parameter' : 'parameters'}?\n\n${names.join('\n')}`)) return;
    deleting = remove.disabled = true;
    try {
      await request('parameters', { ...context, operation: 'delete-many', selected, confirmed: true });
      if (await refresh()) showMessage(`Deleted ${selected.length} ${selected.length === 1 ? 'parameter' : 'parameters'}.`);
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
    finally { deleting = false; updateSelection(); }
  }, 'quiet-button danger-button');
  const batchActions = tableBatchActions(remove);
  const updateSelection = () => {
    remove.disabled = deleting || !selection.size;
    batchActions.update(selection.size);
  };
  const actions = node('div', 'activity-heading-actions');
  if (!activity) actions.append(button('New parameter', () => openEditor(), 'primary-button'), actionGroup('Parameter tools', [
    button('New Activity group', () => openGroupEditor()),
    button('Download Excel', async () => {
      try {
        const response = await fetch(`/api/parameters/export?${new URLSearchParams(context)}`, { headers: { Authorization: `Bearer ${token}` } });
        if (!response.ok) await readResponse(response);
        downloadBlob('parameters.xlsx', await response.blob());
      } catch (error) { showMessage(error.message, true); }
    }),
  ]));
  title.append(actions);
  if (activity) rememberActivityDetails(activity, 'parameters');
  view.replaceChildren(title, ...(activity ? [activityDetailsTabs(activity, 'parameters')] : []),
    controls.details, batchActions.element, content, ...(flows ? [flows.section] : []));

  function openEditor(item, scope) {
    const editor = parameterEditor(item, activity, scope, async () => {
      const restoreFocus = item && editor.isConnected;
      editor.remove();
      await refresh(restoreFocus ? keyFor(item) : undefined);
    });
    revealActivityEditor(editor, title);
  }

  function openGroupEditor(group) {
    const editor = parameterGroupEditor(group, data.groups, context, async () => {
      editor.remove();
      await refresh();
    });
    revealActivityEditor(editor, title);
  }

  async function refresh(focus) {
    if (sequence !== viewSequence) return false;
    const id = ++latestRequest;
    view.setAttribute('aria-busy', 'true');
    try {
      const params = new URLSearchParams({ ...context, ...(activity ? { activity: activity.id } : { flows: true }) });
      const result = await request(`parameters?${params}`);
      if (sequence !== viewSequence || id !== latestRequest) return false;
      data = result;
      const current = new Map(data.parameters.filter(item => !item.readOnly).map(item => [keyFor(item), item]));
      for (const key of selection.keys()) {
        const item = current.get(key);
        if (item) selection.set(key, { id: item.id, scope: item.scope, name: item.name, group: item.group });
        else selection.delete(key);
      }
      render(focus);
      if (flows) flows.setRows(data.flows);
      return true;
    } catch (error) {
      if (sequence === viewSequence && id === latestRequest) showMessage(error.message, true);
      return false;
    } finally {
      if (sequence === viewSequence && id === latestRequest) view.setAttribute('aria-busy', 'false');
    }
  }

  function render(focus) {
    const batch = data.parameters.filter(item => !item.readOnly).length > 1;
    updateSelection();
    if (!batch) batchActions.element.hidden = true;
    const filtered = controls.filterRows(data.parameters);
    const visible = controls.visibleColumns();
    const panels = [];
    let focusTarget;
    for (const scope of ['Project', 'Database', 'Activity']) {
      const kind = scope.toLowerCase();
      const group = kind === 'project' && controls.group() === 'group' ? '' : controls.group();
      const items = controls.groupRows(filtered.filter(row => row.scope === kind), group);
      const rows = items.map(item => {
        const key = keyFor(item);
        const action = item.readOnly ? button('Inspect', () => inspectParameterUncertainty(item, title, sequence), 'text-button')
          : button('Edit', () => openEditor(item));
        action.setAttribute('aria-label', item.readOnly ? 'Inspect uncertainty' : 'Edit parameter');
        if (focus === key) focusTarget = action;
        const cells = [...visible.map(([field]) => item[field] === '' || item[field] == null ? '—' : item[field]), action];
        if (!batch) return cells;
        if (item.readOnly) return ['', ...cells];
        const checkbox = node('input');
        checkbox.type = 'checkbox';
        checkbox.checked = selection.has(key);
        checkbox.setAttribute('aria-label', `Select ${scope} parameter ${item.name} in ${item.group}`);
        checkbox.addEventListener('change', () => {
          if (checkbox.checked) selection.set(key, { scope: kind, id: item.id, name: item.name, group: item.group });
          else selection.delete(key);
          updateSelection();
        });
        return [checkbox, ...cells];
      });
      const canAdd = activity && (kind === 'project' || (!activity.readOnly && (kind === 'database' || data.canAddActivity)));
      const add = canAdd ? button(`New ${kind} parameter`, () => openEditor(undefined, kind)) : undefined;
      const headers = [...visible.map(([, label]) => label), 'Actions'];
      if (batch) headers.unshift('Select');
      const grid = table(headers, rows);
      grid.classList.add('parameter-grid');
      const heads = grid.querySelectorAll('th');
      for (const [index, [field]] of visible.entries()) {
        const column = index + Number(batch);
        heads[column].dataset.parameterColumn = field;
        if (field === 'amount') {
          for (const row of grid.querySelector('table').rows) row.cells[column].classList.add('numeric');
        }
      }
      controls.addGroups(grid, items, kind, group);
      panels.push(panel(`${scope} parameters`, rows.length ? grid :
        node('p', 'empty', data.parameters.some(item => item.scope === kind) ? 'No parameters match these filters.' : `No ${kind} parameters.`), add));
    }
    if (data.groups?.length) panels.push(panel('Activity groups', table(['Group', 'Dependencies', 'Actions'], data.groups.map(group => [
      group.name, group.dependencies.join(' › ') || '—', button('Edit group', () => openGroupEditor(group)),
    ]))));
    content.replaceChildren(...panels);
    if (focus) {
      const control = focusTarget && !focusTarget.closest('[hidden]') ? focusTarget : controls.details.querySelector('summary');
      control.focus({ preventScroll: true });
    }
  }

  await refresh();
}

async function inspectParameterUncertainty(item, title, sequence) {
  try {
    const content = await uncertaintyEditor({ ...item, unit: 'parameter amount' }, undefined, false);
    if (sequence !== viewSequence) return;
    const close = frameCloseButton(() => content.closest('.activity-editor').remove());
    revealActivityEditor(panel(`Uncertainty for ${item.name}`, content, close), title);
    close.focus();
  } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
}

function parameterizedFlowsPanel(sequence, context) {
  const columns = [['product', 'Product or flow'], ['process', 'Process'], ['location', 'Location'], ['database', 'Database'],
    ['amount', 'Amount'], ['unit', 'Unit'], ['formula', 'Formula'], ['uncertaintySummary', 'Uncertainty'], ['comment', 'Comment']];
  const display = node('div');
  const controls = localTableOptions(columns, {
    title: 'Parameterized flow table options', filterLabel: 'Filter flow column', groupLabel: 'Group flows by',
  }, render);
  const section = panel('Parameterized flows', [controls.details, display]);
  const caption = section.querySelector('h2');
  caption.tabIndex = -1;
  let rows = [];
  let sortedBy;
  let ascending = true;
  const edit = async (summary, field) => {
    if (!canLeaveView()) return;
    const selector = `[data-flow-editor="${field}"][data-flow-id="${CSS.escape(summary.id)}"]`;
    const focusCell = () => {
      const control = display.querySelector(selector);
      (control && !control.closest('[hidden]') ? control : caption).focus();
    };
    const content = node('div', '', node('p', 'muted', 'Loading flow…'));
    const close = frameCloseButton(() => {
      if (!canLeaveView()) return;
      editor.remove();
      focusCell();
    });
    const editor = panel(`${summary.product} · ${summary.process}`, content, close);
    revealActivityEditor(editor, section.firstElementChild);
    const saved = async () => {
      if (sequence !== viewSequence) return;
      const state = await request('parameters?' + new URLSearchParams({ ...context, flows: true })).catch(() => null);
      if (sequence !== viewSequence) return;
      const restoreFocus = editor.isConnected;
      editor.remove();
      if (state) {
        rows = state.flows;
        render();
      }
      if (restoreFocus) focusCell();
      showMessage(state ? 'Flow updated.' : 'Flow saved. Reopen Parameters to refresh the list.', !state);
    };
    try {
      const activity = await request(`activity?id=${encodeURIComponent(summary.processId)}`);
      if (!editor.isConnected || sequence !== viewSequence) return;
      const flow = activity.flows.find(item => item.id === summary.id);
      if (!flow) throw new Error('This flow has changed. Reopen Parameters to see the current list.');
      if (activity.readOnly && field !== 'uncertainty') throw new Error('This database is read-only.');
      let form;
      if (field === 'formula') form = flowFormulaForm(activity, flow, saved);
      else if (field === 'comment') form = flowCommentForm(activity, flow, saved);
      else {
        const draft = `uncertainty-${flow.id}`;
        const update = activity.readOnly ? undefined : async fields => {
          await request('flow/manage', { ...flowContext(activity, flow), ...fields });
          setDraft(activity, draft, false);
          await saved();
        };
        form = await uncertaintyEditor(flow, update);
        if (update) form.addEventListener('input', () => setDraft(activity, draft, true));
      }
      if (!editor.isConnected || sequence !== viewSequence) return;
      content.replaceChildren(form);
      (form.querySelector('input:not(:disabled):not([readonly]), textarea, select:not(:disabled), button:not(:disabled)') || close).focus();
    } catch (error) {
      if (!editor.isConnected || sequence !== viewSequence) return;
      editor.remove();
      focusCell();
      showMessage(error.message, true);
    }
  };
  const editorCell = (flow, field, value, action) => {
    if (flow.readOnly && field !== 'uncertainty') return value;
    const control = button(value, () => edit(flow, field), 'text-button');
    control.setAttribute('aria-label', action);
    control.dataset.flowEditor = field;
    control.dataset.flowId = flow.id;
    return control;
  };
  function render(focus) {
    const filtered = controls.filterRows(rows);
    if (!filtered.length) {
      display.replaceChildren(node('p', 'empty', rows.length ? 'No parameterized flows match these filters.' : 'No indexed flow formulas in this Project.'));
      return;
    }
    if (sortedBy) filtered.sort((first, second) => {
      const field = sortedBy === 'uncertaintySummary' ? 'uncertainty' : sortedBy;
      const a = first[field];
      const b = second[field];
      const order = typeof a === 'number' && typeof b === 'number' ? a - b : String(a ?? '').localeCompare(String(b ?? ''));
      return ascending ? order : -order;
    });
    const ordered = controls.groupRows(filtered);
    const visible = controls.visibleColumns();
    const grid = table(visible.map(([, title]) => title), ordered.map(flow => visible.map(([field]) => {
      if (field === 'process') return button(flow.process, () => openActivity(flow.processId, flow.id), 'text-button');
      if (field === 'formula') return editorCell(flow, field, flow.formula, `Edit formula: ${flow.formula}`);
      if (field === 'uncertaintySummary') return editorCell(flow, 'uncertainty',
        flow.uncertaintySummary || (flow.readOnly ? 'Inspect uncertainty' : 'Set uncertainty'),
        `${flow.readOnly ? 'Inspect' : 'Edit'} uncertainty for ${flow.product}`);
      if (field === 'comment') return editorCell(flow, field, flow.comment || (flow.readOnly ? '—' : 'Add comment'),
        `Edit comment for ${flow.product}`);
      return flow[field];
    })));
    grid.querySelector('table').setAttribute('aria-label', 'Parameterized flows');
    grid.classList.add('parameter-grid');
    let focusTarget;
    grid.querySelectorAll('th').forEach((cell, index) => {
      const [key, title] = visible[index];
      if (key === 'amount') {
        for (const row of grid.querySelector('table').rows) row.cells[index].classList.add('numeric');
      }
      const sort = button(title, () => {
        ascending = sortedBy !== key || !ascending;
        sortedBy = key;
        render(key);
      }, 'text-button');
      cell.replaceChildren(sort);
      if (key === focus) focusTarget = sort;
      if (key === sortedBy) {
        cell.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
        const direction = node('span', '', ascending ? ' ↑' : ' ↓');
        direction.setAttribute('aria-hidden', 'true');
        sort.append(direction);
      }
    });
    controls.addGroups(grid, ordered, '');
    display.replaceChildren(grid);
    focusTarget?.focus();
  }
  return { section, setRows(updated) { rows = updated; render(); } };
}

function activityOptions(activities, kind) {
  const labels = activities.map(row => [
    (kind === 'products' ? row.product || row.name : row.name || row.product) || row.id,
    row.location, row.unit, row.database, providerKind(row) === 'waste' ? 'Waste' : '',
  ].filter(Boolean).join(' · '));
  const counts = new Map();
  for (const label of labels) counts.set(label, (counts.get(label) || 0) + 1);
  return activities.map((row, index) => {
    const label = labels[index];
    return new Option(counts.get(label) > 1 ? `${label} · ID ${row.id}` : label, row.id);
  });
}

function activityPicker(kind, label, { preserveSelection = false } = {}) {
  const group = node('div', 'project-form activity-picker');
  const query = node('input');
  query.type = 'search';
  const activity = node('select');
  activity.append(new Option(`Choose ${label.toLowerCase()}`, ''));
  let revision = 0;
  query.addEventListener('input', () => { revision++; });
  const search = button('Find Activities', async () => {
    const requested = ++revision;
    try {
      const { activities, total } = await request(`activities?${new URLSearchParams({ kind, q: query.value })}`);
      if (requested !== revision || !activity.isConnected) return;
      const previous = activity.value;
      const options = activityOptions(activities, kind);
      activity.replaceChildren(new Option(total ? `Choose ${label.toLowerCase()} (${total} matches)` : 'No matches', ''), ...options);
      if (preserveSelection && previous) {
        if (options.some(option => option.value === previous)) activity.value = previous;
        else activity.dispatchEvent(new Event('change', { bubbles: true }));
      }
      activity.focus();
    } catch (error) { if (requested === revision) showMessage(error.message, true); }
  });
  query.addEventListener('keydown', event => {
    if (event.key === 'Enter') { event.preventDefault(); search.click(); }
  });
  group.append(settingsField('Activity name', query), search, settingsField(label, activity));
  return [group, activity, query];
}

function parameterEditor(item, origin, initialScope, onSave) {
  const content = node('div');
  const form = node('form', 'project-form');
  const scope = node('select');
  scope.append(new Option('Project', 'project'), new Option('Database', 'database'), new Option('Activity', 'activity'));
  scope.value = item?.scope || initialScope || 'project';
  const database = node('select');
  database.append(new Option('Choose a writable database', ''), ...project.databases.filter(db => !db.readOnly).map(db => new Option(db.name, db.name)));
  const databaseField = settingsField('Database', database);
  const [picker, activity] = activityPicker('processes', 'Process');
  const group = node('input');
  group.placeholder = 'Use the process group';
  const groupField = settingsField('Group name', group);
  const refresh = () => {
    database.required = !item && !origin && scope.value === 'database';
    databaseField.hidden = !database.required;
    activity.required = !item && !origin && scope.value === 'activity';
    picker.hidden = groupField.hidden = !activity.required;
  };
  scope.addEventListener('change', refresh);
  refresh();
  const name = node('input');
  name.required = true;
  name.value = item?.name || '';
  const amount = node('input');
  amount.type = 'number';
  amount.step = 'any';
  amount.required = true;
  amount.value = item?.amount ?? 1;
  const formula = node('input');
  formula.value = item?.formula || '';
  const setAmountAccess = () => { amount.readOnly = Boolean(formula.value.trim()); };
  formula.addEventListener('input', setAmountAccess);
  setAmountAccess();
  const comment = node('textarea');
  comment.value = item?.comment || '';
  const context = projectContext(origin || project);
  const formulaField = formulaSuggestions(formula, () => ({ ...context, scope: scope.value,
    ...(item ? { id: item.id } : { database: origin?.database || database.value,
      activity: origin?.id || activity.value, group: group.value }) }));
  const save = async (operation, values) => {
    await request('parameters', { ...context, operation, scope: scope.value, id: item?.id, ...values });
    setEditorDraft(form, false);
    await onSave();
  };
  const submit = node('button', 'primary-button', 'Save parameter');
  submit.type = 'submit';
  if (!item && !origin) form.append(settingsField('Scope', scope), databaseField, picker, groupField);
  form.append(settingsField('Name', name), settingsField('Amount', amount), formulaField, settingsField('Comment', comment), submit);
  if (item) form.append(button('Uncertainty', async () => {
    try {
      const extra = await uncertaintyEditor({ ...item, unit: 'parameter amount' }, ({ uncertainty }) => save('edit', { uncertainty }), false);
      content.querySelector('.parameter-uncertainty')?.remove();
      extra.classList.add('parameter-uncertainty');
      content.append(extra);
    } catch (error) { showMessage(error.message, true); }
  }), button('Delete parameter', async () => {
    if (!window.confirm(`Delete parameter “${item.name}” from ${item.group}?`)) return;
    try { await save('delete', { confirmed: true }); }
    catch (error) { showMessage(error.message, true); }
  }));
  form.append(button('Cancel', () => form.closest('.activity-editor').remove()));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try { await save(item ? 'edit' : 'create', { name: name.value.trim(), amount: amount.valueAsNumber,
      formula: formula.value, comment: comment.value, database: origin?.database || database.value,
      activity: origin?.id || activity.value, group: group.value }); }
    catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  content.append(form);
  return trackEditorDraft(panel(item?.name || 'New parameter', content));
}

function parameterGroupEditor(group, groups, context, onSave) {
  const form = node('form', 'project-form');
  const name = node('input');
  name.required = true;
  name.value = group?.name || '';
  const [picker, activity] = activityPicker('processes', 'Process');
  activity.required = !group;
  const dependencies = node('textarea');
  dependencies.value = group?.dependencies.join('\n') || '';
  const save = async (operation, values) => {
    await request('parameters', { ...context, operation, group: name.value.trim(), ...values });
    setEditorDraft(form, false);
    await onSave();
  };
  if (group) {
    form.append(settingsField('Dependency groups in order, one per line', dependencies));
    const available = groups.filter(item => item.name !== group.name).map(item => item.name);
    if (available.length) form.append(node('p', 'muted', `Available groups: ${available.join(', ')}`));
  } else form.append(settingsField('Activity group name', name), picker);
  const submit = node('button', 'primary-button', 'Save group');
  submit.type = 'submit';
  form.append(submit);
  if (group) form.append(button('Delete group', async () => {
    if (!window.confirm(`Delete parameter group “${group.name}”?`)) return;
    try { await save('delete-group', { confirmed: true }); }
    catch (error) { showMessage(error.message, true); }
  }));
  form.append(button('Cancel', () => form.closest('.activity-editor').remove()));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try { await save(group ? 'dependencies' : 'create-group', { activity: activity.value,
      dependencies: dependencies.value.split('\n').map(line => line.trim()).filter(Boolean) }); }
    catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  return trackEditorDraft(panel(group?.name || 'New Activity group', form));
}

function categoryTree(rows, context, selection, selected, onSelection, { group, visible, expandedBranches, expanded }) {
  const controls = [];
  const selectedItems = members => members.every(item => selection.has(item)) ? selected() : members;
  function updateCheckbox({ input, members }) {
    const count = members.filter(item => selection.has(item)).length;
    input.checked = count === members.length;
    input.indeterminate = count > 0 && !input.checked;
  }
  const checkbox = (label, members) => {
    const input = node('input');
    input.type = 'checkbox';
    input.setAttribute('aria-label', label);
    const control = { input, members };
    controls.push(control);
    updateCheckbox(control);
    input.addEventListener('change', () => {
      for (const item of members) {
        if (input.checked) selection.add(item);
        else selection.delete(item);
      }
      controls.forEach(updateCheckbox);
      onSelection();
    });
    return input;
  };

  const factorCount = count => count === 1 ? '1 factor' : `${count ?? 0} factors`;
  function leaf(category, name) {
    const entry = node('div', 'category-leaf');
    const path = category.name.join(' › ');
    const open = button(visible.has('name') ? name : 'Open', () => openCategory(category.name), 'text-button');
    if (!visible.has('name')) open.setAttribute('aria-label', `Open ${path}`);
    open.title = path;
    makeCategoryDraggable(open, context, () => selectedItems([category]));
    const select = checkbox(`Select ${path}`, [category]);
    const identity = node('div', 'category-choice', select);
    identity.append(open);
    entry.append(identity);
    const metadata = [visible.has('unit') && category.unit, visible.has('count') && factorCount(category.count)].filter(Boolean);
    if (metadata.length) entry.append(node('span', 'muted category-metadata', metadata.join(' · ')));
    return entry;
  }

  function branch(label, path, members, content, initiallyOpen, identity = path) {
    const key = JSON.stringify([group, identity]);
    const item = node('li', 'category-branch', checkbox(`Select categories under ${path.join(' › ')}`, members));
    const details = node('details');
    details.open = expandedBranches.get(key) ?? initiallyOpen;
    details.addEventListener('toggle', () => { if (details.isConnected) expandedBranches.set(key, details.open); });
    const summary = node('summary', '', label);
    makeCategoryDraggable(summary, context, () => selectedItems(members));
    details.append(summary, ...content);
    item.append(details);
    return item;
  }

  if (group !== 'path') {
    const list = node('ul', 'category-tree');
    const flat = categories => categories.map(category => node('li', '', leaf(category, category.name.join(' › '))));
    if (!group) {
      list.append(...flat(rows.map(row => row.category)));
      return list;
    }
    const groups = new Map();
    for (const row of rows) {
      const value = row[group];
      if (!groups.has(value)) groups.set(value, []);
      groups.get(value).push(row.category);
    }
    for (const [value, members] of groups) {
      const label = group === 'count' ? factorCount(value) : value || 'Unspecified';
      const items = node('ul', 'category-tree');
      items.append(...flat(members));
      list.append(branch(label, [label], members, [items], true, value));
    }
    return list;
  }

  const tree = new Map();
  for (const { category } of rows) {
    let level = tree;
    category.name.forEach((name, index) => {
      if (!level.has(name)) level.set(name, { children: new Map(), members: [] });
      const item = level.get(name);
      item.members.push(category);
      if (index === category.name.length - 1) item.category = category;
      level = item.children;
    });
  }
  const render = (level, ancestors = []) => {
    const list = node('ul', 'category-tree');
    for (const [name, item] of level) {
      const path = [...ancestors, name];
      if (item.children.size) {
        const children = item.category ? [leaf(item.category, name)] : [];
        children.push(render(item.children, path));
        list.append(branch(name, path, item.members, children, expanded || tree.size === 1));
      } else list.append(node('li', '', leaf(item.category, name)));
    }
    return list;
  };
  return render(tree);
}

async function stageImpactFile(file, context, id) {
  const query = new URLSearchParams({ ...context, filename: file.name });
  if (id) query.set('id', id);
  return readResponse(await fetch(`/api/impact-files/upload?${query}`, {
    method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: file,
  }));
}

function impactFileView(categoriesToExport = [], releaseReview) {
  markNavigation('categories');
  const title = heading('Impact Category files', project.project, { label: 'Impact categories', action: () => navigate('categories') });
  const options = [['ab-xlsx', 'Activity Browser Excel'], ['ab-csv', 'Activity Browser CSV pair'],
    ['bw2io-xlsx', 'bw2io Excel'], ['bw2io-csv', 'bw2io CSV with metadata']];
  const format = node('select');
  format.append(...[...options, ['ecoinvent-xlsx', 'ecoinvent LCIA Implementation Excel']].map(([value, label]) => new Option(label, value)));
  const form = node('form', 'project-form');
  const files = node('input');
  files.type = 'file';
  files.multiple = true;
  files.accept = '.xlsx,.csv,.zip';
  files.required = !releaseReview;
  const biosphere = node('select');
  biosphere.required = true;
  biosphere.append(new Option('Choose a biosphere database', ''), ...project.databases.map(db => new Option(db.name, db.name)));
  if (releaseReview) {
    format.value = 'ecoinvent-xlsx';
    format.disabled = true;
    biosphere.value = releaseReview.biosphere;
  }
  const conflict = node('select');
  conflict.append(new Option('Skip existing categories', 'skip'), new Option('Prefix conflicting names', 'rename_prefix'),
    new Option('Replace existing categories', 'overwrite'));
  const prefix = node('input');
  const prefixField = settingsField('Prefix', prefix);
  const refreshPrefix = () => { prefix.required = conflict.value === 'rename_prefix'; prefixField.hidden = !prefix.required; };
  conflict.addEventListener('change', refreshPrefix);
  refreshPrefix();
  const review = node('button', 'primary-button', 'Review import');
  review.type = 'submit';
  const metadata = node('div', 'impact-file-metadata');
  metadata.hidden = true;
  const editors = new Map();
  const conflictNames = node('div', 'impact-conflict-names');
  conflictNames.hidden = true;
  const renameEditors = new Map();
  const renderConflictNames = names => {
    if (names.length === renameEditors.size && names.every(name => renameEditors.has(JSON.stringify(name)))) return;
    const previous = new Map(renameEditors);
    renameEditors.clear();
    conflictNames.replaceChildren();
    conflictNames.hidden = !names.length;
    if (!names.length) return;
    const rows = names.map(source => {
      const key = JSON.stringify(source);
      const label = source.join(' › ');
      const edit = node('input');
      edit.setAttribute('aria-label', `New name for ${label}`);
      edit.value = previous.get(key)?.edit.value ?? source.join('::');
      renameEditors.set(key, { source, edit });
      return [label, edit];
    });
    conflictNames.append(node('h3', '', 'Rename individual conflicts'),
      node('p', 'muted', 'Use :: between name levels. An unchanged name follows the bulk policy.'),
      table(['Existing name', 'Import as'], rows));
  };
  form.append(settingsField('Format', format), ...(releaseReview ? [] : [settingsField('Files', files)]),
    settingsField('Biosphere', biosphere),
    settingsField('Existing names', conflict), prefixField, metadata, conflictNames, review);
  const extra = node('div');
  const area = node('div');
  area.append(form, extra);
  const context = projectContext();
  let id = releaseReview?.id;
  let fileRevision = 0;
  let reviewedRevision = releaseReview ? fileRevision : undefined;
  let formRevision = 0;
  const clearFileFields = () => {
    editors.clear();
    metadata.replaceChildren();
    metadata.hidden = true;
    renderConflictNames([]);
  };
  const discard = async () => {
    const batch = id;
    id = undefined;
    reviewedRevision = undefined;
    clearFileFields();
    extra.replaceChildren();
    if (batch) await request('impact-files/discard', { ...context, id: batch });
  };
  const cancel = button('Cancel import', async () => {
    cancel.disabled = true;
    try {
      await discard();
      if (releaseReview && form.isConnected) navigate('jobs');
    }
    catch (error) { showMessage(error.message, true); }
  });
  cancel.disabled = !id;
  form.append(cancel);
  form.addEventListener('input', event => {
    ++formRevision;
    extra.replaceChildren();
    if (event.target === format || event.target === files) {
      ++fileRevision;
      clearFileFields();
    }
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    review.disabled = cancel.disabled = true;
    showMessage('');
    const revision = formRevision;
    const source = fileRevision;
    const selectedFiles = Array.from(files.files);
    const values = { ...context, format: format.value, biosphere: biosphere.value, conflict: conflict.value, prefix: prefix.value };
    try {
      if (reviewedRevision !== source) {
        await discard();
        for (const file of selectedFiles) ({ id } = await stageImpactFile(file, context, id));
        if (values.format.startsWith('bw2io-')) {
          const records = await request('impact-files/metadata', { ...context, id, format: values.format });
          if (source !== fileRevision || !form.isConnected) return;
          metadata.append(node('p', 'muted', 'Separate Impact Category name levels with ::.'), table(
            ['File', 'Method name', 'Unit', 'Description'], records.files.map(record => {
              const method = node('input');
              method.required = true;
              const unit = node('input');
              const description = node('textarea');
              description.rows = 2;
              method.setAttribute('aria-label', `Method name for ${record.filename}`);
              unit.setAttribute('aria-label', `Unit for ${record.filename}`);
              description.setAttribute('aria-label', `Description for ${record.filename}`);
              method.value = record.method;
              method.addEventListener('input', () => renderConflictNames([]));
              unit.value = record.unit;
              description.value = record.description;
              editors.set(record.filename, () => ({ method: method.value, unit: unit.value, description: description.value }));
              return [record.filename, method, unit, description];
            })
          ));
          metadata.hidden = false;
        }
        reviewedRevision = source;
      }
      if (revision !== formRevision || !form.isConnected) return;
      extra.replaceChildren();
      const fileMetadata = Object.fromEntries(Array.from(editors, ([filename, read]) => [filename, read()]));
      const renames = Array.from(renameEditors.values(), ({ source, edit }) => ({ source, destination: edit.value.trim() }))
        .filter(({ source, destination }) => destination && destination !== source.join('::'));
      const payload = { ...values, id, fileMetadata, renames };
      const report = await request('impact-files/review', payload);
      if (revision !== formRevision || !form.isConnected) return;
      renderConflictNames(report.conflicts);
      const summary = node('p', 'muted impact-import-summary', `${report.names.length} ${report.names.length === 1 ? 'category' : 'categories'} ready · ` +
        `${report.linked} linked ${report.linked === 1 ? 'factor' : 'factors'} · ${report.unlinked} unmatched ${report.unlinked === 1 ? 'factor' : 'factors'}`);
      extra.append(summary);
      if (report.conflicts.length && report.names.length) {
        const list = node('ul');
        const replacements = new Set(report.replacements.map(name => JSON.stringify(name)));
        for (const name of report.names) {
          const label = name.join(' › ');
          list.append(node('li', '', replacements.has(JSON.stringify(name)) ? `${label} (replace existing)` : label));
        }
        const destinations = node('details', 'impact-import-destinations');
        destinations.append(node('summary', '', 'Categories to import'), list);
        extra.append(destinations);
      }
      if (report.unmatched.length) extra.append(table(['Impact Category', 'Unmatched flow', 'Categories', 'Amount'],
        report.unmatched.slice(0, 25).map(row => [row.method.join(' › '), row.name, row.categories.join(' › '), row.amount])));
      const actions = node('div', 'project-form');
      const [leaveField, drop] = settingCheckbox('Skip unmatched factors', false);
      let importing = false;
      const commit = button('Import categories', async () => {
        const replacements = report.replacements.length;
        if (replacements && !window.confirm(`Replace ${replacements} existing Impact ${replacements === 1 ? 'Category' : 'Categories'}?`)) return;
        importing = true;
        commit.disabled = review.disabled = cancel.disabled = true;
        try {
          const result = await request('impact-files/commit', { ...payload, dropUnlinked: drop.checked,
            confirmed: Boolean(replacements), reviewedNames: report.names, reviewedReplacements: report.replacements });
          id = undefined;
          if (!form.isConnected) return;
          project = await request('project');
          showMessage(`${result.names.length} Impact ${result.names.length === 1 ? 'Category' : 'Categories'} imported.`);
          navigate('categories');
        } catch (error) { showMessage(error.message, true); }
        finally {
          importing = review.disabled = false;
          cancel.disabled = !id;
          refresh();
        }
      }, 'primary-button');
      const refresh = () => { commit.disabled = importing || !report.names.length || Boolean(report.unlinked && !drop.checked); };
      drop.addEventListener('change', refresh);
      refresh();
      if (report.unlinked) actions.append(leaveField, button('Download unmatched CSV', () => {
        const escape = value => `"${String(value).replaceAll('"', '""')}"`;
        const rows = report.unmatched.map(row => [row.method.join('::'), row.name, row.categories.join('::'), row.amount].map(escape).join(','));
        download('unmatched-cfs.csv', ['method,name,categories,amount', ...rows].join('\n'), 'text/csv;charset=utf-8');
      }));
      actions.append(commit);
      extra.append(actions);
    } catch (error) { if (revision === formRevision && form.isConnected) showMessage(error.message, true); }
    finally {
      review.disabled = false;
      cancel.disabled = !id;
    }
  });

  const exports = node('form', 'project-form');
  const selected = node('select');
  selected.multiple = true;
  selected.size = 5;
  selected.required = true;
  const preselected = new Set(categoriesToExport.map(name => JSON.stringify(name)));
  request('impact-categories').then(({ categories }) => selected.append(...categories.map(item => {
    const value = JSON.stringify(item.name);
    return new Option(item.name.join(' › '), value, false, preselected.has(value));
  }))).catch(error => showMessage(error.message, true));
  const exportFormat = node('select');
  exportFormat.append(...options.map(([value, label]) => new Option(label, value)));
  const exportButton = node('button', 'primary-button', 'Download categories');
  exportButton.type = 'submit';
  const downloadCategories = async (control, names) => {
    control.disabled = true;
    try {
      const params = new URLSearchParams({ ...context, format: exportFormat.value });
      if (names) params.set('names', JSON.stringify(names));
      const response = await fetch(`/api/impact-files/download?${params}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) await readResponse(response);
      const name = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition'))?.[1];
      downloadBlob(name || 'impact-categories', await response.blob());
    } catch (error) { showMessage(error.message, true); }
    finally { control.disabled = false; }
  };
  const template = button('Download template', () => downloadCategories(template));
  exports.append(settingsField('Categories to export', selected), settingsField('Export or template format', exportFormat), exportButton, template);
  exports.addEventListener('submit', event => {
    event.preventDefault();
    downloadCategories(exportButton, [...selected.selectedOptions].map(option => JSON.parse(option.value)));
  });
  return [title, ...taskForms('Impact category file tasks', [
    ['Import', panel('Import', area)],
    ['Export and templates', panel('Export and templates', exports)],
  ], categoriesToExport.length && !releaseReview ? 1 : 0)];
}

async function openCategory(name, offset = 0, { order, editable, focus, tableOptions, keepView = false } = {}) {
  if (!canLeaveView()) return false;
  const key = openViewKey('Impact category', name);
  const existing = openViews.get(key);
  order ??= existing?.factorOrder;
  editable ??= existing?.factorEditable ?? false;
  tableOptions ??= existing?.factorTable || {
    filters: new Map(), group: '', hidden: new Set(), collapsed: new Set(), column: 'name', open: false,
  };
  let sequence = keepView ? viewSequence : ++viewSequence;
  currentView = 'categories';
  markNavigation('categories');
  const title = heading(name.at(-1), name.slice(0, -1).join(' › '), { label: 'Impact categories', action: () => navigate('categories') });
  if (!keepView) view.replaceChildren(title);
  view.setAttribute('aria-busy', 'true');
  try {
    const params = new URLSearchParams({ ...projectContext(), name: JSON.stringify(name), offset, ...order,
      group: tableOptions.group, filters: JSON.stringify(Object.fromEntries(tableOptions.filters)) });
    const category = await request(`impact-category?${params}`);
    if (sequence !== viewSequence) return false;
    if (keepView) {
      sequence = ++viewSequence;
      view.replaceChildren(title);
    }
    history.replaceState(null, '', `?${new URLSearchParams({ category: JSON.stringify(name), project: project.project })}`);
    rememberOpenView('Impact category', name, name.join(' › '), () => openCategory(name, category.offset), 'categories');
    const state = openViews.get(key);
    state.factorOrder = order;
    state.factorEditable = editable;
    state.factorTable = tableOptions;
    const factors = characterizationFactorsPanel(category, title, sequence, state);
    const toggle = button(editable ? 'Done editing' : 'Edit Impact Category', () =>
      openCategory(name, category.offset, { editable: !editable, focus: '[data-edit-impact-category]' }), editable ? 'quiet-button' : 'primary-button');
    toggle.dataset.editImpactCategory = '';
    const actions = node('div', 'row-actions', toggle);
    if (editable) actions.append(actionGroup('Category actions', [
      button('Edit metadata', () => revealActivityEditor(categoryEditor(category, 'edit'), title)),
      button('Rename', () => revealActivityEditor(categoryEditor(category, 'rename'), title)),
      button('Duplicate', () => revealActivityEditor(categoryEditor(category, 'duplicate'), title)),
      button('Delete', async () => {
        if (!window.confirm(`Delete “${name.join(' › ')}” and remove it from calculation setups?`)) return;
        try {
          await request('impact-category/manage', { ...projectContext(), operation: 'delete', name, confirmed: true });
          forgetOpenView('Impact category', name);
          project = await request('project');
          navigate('categories');
        } catch (error) { showMessage(error.message, true); }
      }, 'quiet-button danger-button'),
    ]));
    title.append(actions);
    if (category.description) view.append(panel('Description', node('p', 'empty', category.description)));
    view.append(factors);
    if (category.matchedCount > 100 || tableOptions.filters.size) {
      const end = category.offset + category.factors.length;
      const range = category.matchedCount ? `${category.offset + 1}–${end} of ${category.matchedCount}` : '0 matching factors';
      const controls = node('div', 'pagination', node('span', 'muted', range));
      if (category.matchedCount > 100) {
        const previous = button('Previous', () => openCategory(name, Math.max(0, category.offset - 100)));
        const next = button('Next', () => openCategory(name, end));
        previous.disabled = !category.offset;
        next.disabled = end >= category.matchedCount;
        controls.append(previous, next);
      }
      factors.append(controls);
    }
    if (focus) view.querySelector(focus)?.focus({ preventScroll: true });
    return true;
  } catch (error) {
    if (sequence === viewSequence) showMessage(error.message, true);
    return false;
  }
  finally { if (sequence === viewSequence) view.setAttribute('aria-busy', 'false'); }
}

function characterizationFactorsPanel(category, title, sequence, state) {
  const context = { ...projectContext(), name: category.name, version: category.version };
  const editable = state.factorEditable;
  if (state.factorVersion !== category.version || !editable) {
    state.factorVersion = category.version;
    state.selectedFactors = new Map();
  }
  const selection = state.selectedFactors;
  const batch = editable && category.count > 1;
  let saving = false;
  const add = button('Add factor', () => revealActivityEditor(factorEditor(category), title));
  const remove = button('Delete selected factors', () => {
    const count = selection.size;
    if (!window.confirm(`Delete ${count} selected characterization ${count === 1 ? 'factor' : 'factors'}?`)) return;
    save({ operation: 'delete-factors', rows: [...selection.keys()], confirmed: true });
  }, 'quiet-button danger-button');
  const editUncertainty = button('Edit selected uncertainty', async () => {
    const rows = [...selection.keys()];
    if (!rows.length) return;
    try {
      const first = selection.get(rows[0]);
      const editor = await uncertaintyEditor({ ...first, unit: category.unit }, ({ uncertainty }) =>
        save({ operation: 'set-factor-uncertainty', rows, uncertainty }), false);
      if (sequence !== viewSequence) return;
      const cancel = button('Cancel', () => editor.closest('.activity-editor').remove());
      revealActivityEditor(panel(`Uncertainty for ${rows.length} selected ${rows.length === 1 ? 'factor' : 'factors'}`, editor, cancel), title);
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
  });
  const updateActions = () => {
    add.disabled = saving;
    editUncertainty.disabled = remove.disabled = saving || !selection.size;
    remove.setAttribute('aria-label', selection.size ? `Delete selected factors (${selection.size})` : 'Delete selected factors');
    batchActions.update(batch ? selection.size : 0);
  };
  const tableState = state.factorTable;
  const columns = [['name', 'Elementary flow'], ['categories', 'Categories'], ['database', 'Database'],
    ['region', 'Region'], ['amount', 'Amount'], ['unit', 'Flow unit'], ['uncertainty', 'Uncertainty']];
  const options = tableColumnOptions(columns, {
    title: 'Factor table options', filterLabel: 'Filter factor column', groupLabel: 'Group factors by',
    initialFilter: tableState.column, state: () => tableState, hidden: tableState.hidden,
    onColumnChange: column => { tableState.column = column; },
    async change(changes) {
      options.setBusy(true);
      try {
        const tableOptions = { ...tableState, ...changes, open: options.details.open };
        if (tableOptions.group !== tableState.group) tableOptions.collapsed = new Set();
        return await openCategory(category.name, 0, { tableOptions, keepView: true,
          focus: changes.group !== undefined ? '.factor-table-options select[aria-label="Group factors by"]' : '.factor-table-options input[type="search"]',
        });
      } finally { options.setBusy(false); }
    },
    render,
  });
  options.details.classList.add('factor-table-options');
  options.details.open = tableState.open;
  options.details.addEventListener('toggle', () => { tableState.open = options.details.open; });
  const columnMenu = options.details.querySelector('.metadata-columns');
  columnMenu.open = Boolean(tableState.columnsOpen);
  columnMenu.addEventListener('toggle', () => { tableState.columnsOpen = columnMenu.open; });
  const actions = node('div', 'row-actions', add);
  const batchActions = tableBatchActions(editUncertainty, remove);
  updateActions();
  const target = node('div', 'factor-drop-zone');
  const section = panel(`Characterization factors${category.unit ? ` · ${category.unit}` : ''}`,
    [options.details, batchActions.element, target], editable ? actions : null);
  section.setAttribute('aria-label', 'Characterization factors');

  let listing;
  function render() {
    const visible = columns.filter(([field]) => !tableState.hidden.has(field));
    if (editable) visible.push([null, 'Actions']);
    if (batch) visible.unshift([null, 'Select']);
    const group = tableState.group;
    const groups = [];
    const rows = category.factors.map(factor => {
      const values = { ...factor, name: factor.flowName, region: factor.region || 'Site generic', uncertainty: factor.uncertaintySummary };
      if (group) groups.push([String(values[group] ?? '')]);
      const edit = () => revealActivityEditor(factorEditor(category, factor), title);
      return visible.map(([field, label]) => {
        if (label === 'Select') {
          const select = node('input');
          select.type = 'checkbox';
          select.checked = selection.has(factor.row);
          select.setAttribute('aria-label', `Select factor ${factor.row + 1}: ${factor.flowName}, ${values.region}`);
          select.addEventListener('change', () => {
            if (select.checked) selection.set(factor.row, factor);
            else selection.delete(factor.row);
            updateActions();
          });
          return select;
        }
        if (label === 'Actions') return button('Edit factor', edit);
        if (field === 'name' && factor.flow) return button(factor.flowName, () => openActivity(factor.flow), 'text-button');
        if (field === 'uncertainty') {
          const inspect = button(values.uncertainty || '—', () => showFactorUncertainty(category, factor, title), 'text-button');
          inspect.setAttribute('aria-label', `View uncertainty for ${factor.flowName}, ${values.region}`);
          return inspect;
        }
        if (field === 'amount' && editable) {
          const amount = button(factor.amount, edit, 'text-button');
          amount.setAttribute('aria-label', `Edit amount for ${factor.flowName}, ${values.region}`);
          return amount;
        }
        return values[field];
      });
    });
    const rendered = rows.length ? table(visible.map(([, label]) => label), rows)
      : node('p', 'empty', category.count ? 'No characterization factors match these filters.' : 'This category has no characterization factors.');
    const grid = rendered.querySelector('table');
    if (grid) grid.setAttribute('aria-label', 'Characterization factors');
    for (const [index, [sort, label]] of (grid ? visible : []).entries()) {
      if (!sort) continue;
      const cell = grid.tHead.rows[0].cells[index];
      const current = state.factorOrder?.sort === sort;
      const ascending = state.factorOrder?.direction === 'asc';
      const direction = current && ascending ? 'desc' : 'asc';
      const control = button(label, () => openCategory(category.name, 0, {
        order: { sort, direction }, focus: `[data-factor-sort="${sort}"]`,
      }), 'text-button');
      control.dataset.factorSort = sort;
      if (current) {
        cell.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
        const marker = node('span', '', ascending ? ' ↑' : ' ↓');
        marker.setAttribute('aria-hidden', 'true');
        control.append(marker);
      }
      cell.replaceChildren(control);
      if (sort === 'amount') {
        cell.classList.add('numeric');
        for (const row of grid.tBodies[0].rows) row.cells[index].classList.add('numeric');
      }
    }
    addTableGroups(rendered, groups, tableState.collapsed);
    if (listing) listing.replaceWith(rendered);
    else target.prepend(rendered);
    listing = rendered;
  }
  render();
  if (!editable) return section;
  const picker = factorDropSources(context, target);
  target.before(picker);
  const receive = ({ project: source, revision, providers }) => {
    if (!picker.open) return;
    if (source !== context.project || revision !== context.revision) throw new Error('Choose items from the current Project.');
    save({ operation: 'add-factors', flows: providers });
  };
  const acceptNative = event => picker.open && !saving && (
    event.dataTransfer.types.includes(providerDragInputOnly) || event.dataTransfer.types.includes(providerDragOutputOnly)
  );
  target.addEventListener('dragover', event => {
    if (!acceptNative(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    target.classList.add('drop-active');
  });
  target.addEventListener('dragleave', event => {
    if (!target.contains(event.relatedTarget)) target.classList.remove('drop-active');
  });
  target.addEventListener('drop', event => {
    target.classList.remove('drop-active');
    if (!acceptNative(event)) return;
    event.preventDefault();
    try { receive(JSON.parse(event.dataTransfer.getData(providerDragType))); }
    catch (error) { showMessage(error.message, true); }
  });
  target.addEventListener('provider-drop', event => {
    try { receive(event.detail); }
    catch (error) { showMessage(error.message, true); }
  });

  async function save(values) {
    if (saving || sequence !== viewSequence || !canLeaveView()) return;
    saving = true;
    updateActions();
    try {
      const result = await request('impact-category/manage', { ...context, ...values });
      if (sequence !== viewSequence) return;
      const lastPage = Math.floor(Math.max(0, result.count - 1) / 100) * 100;
      if (result.added || result.deleted || result.updated) {
        await openCategory(category.name, result.added && !state.factorOrder && !tableState.group && !tableState.filters.size
          ? lastPage : Math.min(category.offset, lastPage));
      }
      if (result.updated) {
        showMessage(`Updated uncertainty for ${result.updated} characterization ${result.updated === 1 ? 'factor' : 'factors'}.`);
      } else if (result.deleted) {
        showMessage(`Deleted ${result.deleted} characterization ${result.deleted === 1 ? 'factor' : 'factors'}.`);
      } else {
        const notice = [`Added ${result.added} characterization ${result.added === 1 ? 'factor' : 'factors'}.`];
        if (result.duplicates) notice.push(`Already present: ${result.duplicates}.`);
        if (result.unavailable) notice.push(`Unavailable elementary flows: ${result.unavailable}.`);
        if (result.orphansRemoved) notice.push(`Removed missing flow references: ${result.orphansRemoved}.`);
        showMessage(notice.join(' '));
      }
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
    finally { saving = false; updateActions(); }
  }
  return section;
}

function factorDropSources(context, target) {
  const details = node('details', 'inventory-column-options');
  details.append(node('summary', '', 'Find elementary flows to drag'));
  const form = node('form', 'project-form');
  const query = node('input');
  query.type = 'search';
  const submit = node('button', 'quiet-button', 'Find elementary flows');
  submit.type = 'submit';
  const results = node('div', 'flow-providers');
  const hint = node('p', 'flow-drop-hint', 'Drop elementary flows here to add site-generic factors.');
  hint.hidden = true;
  target.append(hint);
  details.addEventListener('toggle', () => {
    hint.hidden = !details.open;
    target.toggleAttribute('data-factor-drop', details.open);
  });
  form.append(settingsField('Elementary flow search', query), submit);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      const { activities, total } = await request(`activities?${new URLSearchParams({ kind: 'elementary', q: query.value })}`);
      const labels = activityOptions(activities, 'elementary');
      results.replaceChildren(...dragChoiceRows(activities, (_, index) => labels[index].text,
        (source, selected) => enableProviderPointerDrag(source, context, selected, '[data-factor-drop]')));
      if (!activities.length) results.append(node('p', 'muted', 'No matching elementary flows.'));
      if (total > activities.length) results.append(node('p', 'muted', `Showing ${activities.length} of ${total} matches. Refine your search to find more.`));
    } catch (error) { if (details.isConnected) showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  details.append(form, results);
  return details;
}

function categoryEditor(category, operation = 'create') {
  const form = node('form', 'project-form');
  const name = node('textarea');
  name.value = category?.name.join('\n') || '';
  name.required = true;
  const unit = node('input');
  unit.value = category?.unit || '';
  unit.required = true;
  const description = node('textarea');
  description.value = category?.description || '';
  if (operation !== 'edit') form.append(settingsField('Category name, one level per line', name));
  if (['create', 'edit'].includes(operation)) form.append(settingsField('Unit', unit), settingsField('Description', description));
  const submit = node('button', 'primary-button', 'Save category');
  submit.type = 'submit';
  form.append(submit, button('Cancel', () => form.closest('.activity-editor').remove()));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const destination = name.value.split('\n').map(level => level.trim()).filter(Boolean);
    const renamed = operation === 'rename' ? openViews.get(openViewKey('Impact category', category.name)) : null;
    submit.disabled = true;
    try {
      const result = await request('impact-category/manage', { ...projectContext(), operation,
        name: category?.name || destination, destination, unit: unit.value, description: description.value });
      setEditorDraft(form, false);
      if (operation === 'rename') forgetOpenView('Impact category', category.name);
      project = await request('project');
      if (modelPaneBody.contains(form)) showModelPaneSection('categories');
      openCategory(result.name, 0, { order: renamed?.factorOrder, editable: renamed?.factorEditable, tableOptions: renamed?.factorTable });
    } catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  return trackEditorDraft(panel(operation === 'create' ? 'New Impact Category' : `${operation[0].toUpperCase()}${operation.slice(1)} Impact Category`, form));
}

async function showFactorUncertainty(category, factor, title) {
  const sequence = viewSequence;
  try {
    const details = await uncertaintyEditor({ ...factor, unit: category.unit }, null, false);
    if (sequence !== viewSequence) return;
    const close = frameCloseButton(() => details.closest('.activity-editor').remove());
    revealActivityEditor(panel(`Uncertainty · ${factor.flowName}`, details, close), title);
  } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
}

function factorEditor(category, factor) {
  const content = node('div');
  const form = node('form', 'project-form');
  const provider = node('select');
  provider.append(new Option('Choose a flow', ''));
  provider.required = !factor;
  const region = node('input');
  region.placeholder = 'Site generic';
  const amount = node('input');
  amount.type = 'number';
  amount.step = 'any';
  amount.required = true;
  amount.value = factor?.amount ?? '';
  const context = { ...projectContext(), name: category.name, version: category.version };
  const save = async values => {
    await request('impact-category/manage', { ...context, flow: factor ? factor.flow : provider.value,
      row: factor?.row, region: factor ? factor.region : region.value.trim() || null, amount: amount.valueAsNumber, ...values });
    setEditorDraft(form, false);
    openCategory(category.name, category.offset);
  };
  if (!factor) {
    const query = node('input');
    query.type = 'search';
    form.append(settingsField('Elementary flow name', query), button('Find elementary flows', async () => {
      try {
        const { activities } = await request(`activities?${new URLSearchParams({ kind: 'elementary', q: query.value })}`);
        provider.replaceChildren(new Option(activities.length ? 'Choose a flow' : 'No matches', ''), ...activities.map(flow =>
          new Option(`${flow.name} · ${flow.database} · ${flow.unit}`, flow.id)));
        provider.focus();
      } catch (error) { showMessage(error.message, true); }
    }), settingsField('Elementary flow', provider), settingsField('Region', region));
  }
  const submit = node('button', 'primary-button', 'Save factor');
  submit.type = 'submit';
  form.append(settingsField(`Amount${category.unit ? ` (${category.unit})` : ''}`, amount), submit);
  if (factor) form.append(button('Uncertainty', async () => {
    try {
      const editor = await uncertaintyEditor({ ...factor, unit: category.unit }, ({ uncertainty }) =>
        save({ operation: 'edit-factor', uncertainty }), false);
      content.querySelector('.factor-uncertainty')?.remove();
      editor.classList.add('factor-uncertainty');
      content.append(editor);
    } catch (error) { showMessage(error.message, true); }
  }), button('Delete factor', async () => {
    if (!window.confirm(`Delete the characterization factor for ${factor.flowName}?`)) return;
    try { await save({ operation: 'delete-factor', confirmed: true }); }
    catch (error) { showMessage(error.message, true); }
  }));
  form.append(button('Cancel', () => content.closest('.activity-editor').remove()));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try { await save({ operation: factor ? 'edit-factor' : 'add-factor' }); }
    catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  content.append(form);
  return trackEditorDraft(panel(factor?.flowName || 'Add characterization factor', content));
}

function heading(title, subtitle, back) {
  const area = node('header', 'heading');
  if (back) area.append(button(back.label, back.action, 'text-button back-button'));
  area.append(node('h1', '', title));
  if (subtitle) area.append(node('p', '', subtitle));
  return area;
}

function applyPreferences(settings, style = false) {
  for (const [index] of (preferences.plotColors || []).entries()) root.style.removeProperty(`--plot-series-${index}`);
  preferences = settings;
  applyOpenViewPosition();
  for (const [index, color] of (settings.plotColors || []).entries()) root.style.setProperty(`--plot-series-${index}`, color);
  if (style || !localStorage.getItem('activity-hub-theme')) {
    if (style) localStorage.removeItem('activity-hub-theme');
    const saved = settings.appearance.theme;
    setTheme(saved && saved !== 'default' ? saved :
      (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
  }
}

function applyOpenViewPosition() {
  const saved = preferences.appearance.pane_tab_position || 'top';
  const side = saved === 'left' || saved === 'right';
  const position = side && compactViewLayout.matches ? 'top' : saved;
  const layout = openViewBar.parentElement;
  if (layout.dataset.position === position) return;
  layout.dataset.position = position;
  openViewBar.dataset.axis = position === 'left' || position === 'right' ? 'vertical' : 'horizontal';
  for (const group of openViewGroups.values()) group.items.dataset.axis = openViewBar.dataset.axis;
  if (position === 'bottom') view.after(openViewBar);
  else if (view.previousElementSibling !== openViewBar) view.before(openViewBar);
  for (const control of openViewBar.querySelectorAll('[data-view-move-handle]')) {
    setViewMoveShortcuts(control, control.closest('[data-movable-view]').parentElement);
  }
  revealSelectedOpenView();
}
compactViewLayout.addEventListener('change', applyOpenViewPosition);
new ResizeObserver(revealSelectedOpenView).observe(openViewBar);

const openTabName = node('div', 'open-tab-name');
openTabName.setAttribute('popover', 'manual');
openTabName.setAttribute('aria-hidden', 'true');
document.body.append(openTabName);
openViewBar.addEventListener('focusin', event => {
  const control = event.target;
  if (!control.matches('.open-view button:first-child:focus-visible') || control.scrollWidth <= control.clientWidth) return;
  openTabName.textContent = control.title;
  openTabName.showPopover();
  const frame = openTabName.getBoundingClientRect();
  const tab = control.getBoundingClientRect();
  const below = tab.bottom + frame.height + 6 < innerHeight;
  openTabName.style.left = `${Math.max(6, Math.min(tab.left, innerWidth - frame.width - 6))}px`;
  openTabName.style.top = `${below ? tab.bottom + 4 : tab.top - frame.height - 4}px`;
});
openViewBar.addEventListener('focusout', () => openTabName.hidePopover());
openViewBar.addEventListener('keydown', event => {
  if (event.key === 'Escape') openTabName.hidePopover();
});

function settingsField(label, control) {
  const field = node('label', '', label);
  if (control.tagName === 'SELECT' && !control.hasAttribute('aria-label')) {
    control.setAttribute('aria-label', label);
  }
  field.append(control);
  return field;
}

function suggestionField(label, input, load, match, complete) {
  const field = node('div', 'suggestion-field');
  input.id = 'suggestion-field-' + ++suggestionSequence;
  input.autocomplete = 'off';
  const caption = node('label', '', label);
  caption.htmlFor = input.id;
  const list = node('ul', 'activity-suggestions');
  list.id = input.id + '-options';
  list.setAttribute('role', 'listbox');
  list.setAttribute('aria-label', label + ' suggestions');
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', list.id);
  field.append(caption, input, list);
  let pending;
  let revision = 0;
  let options = [];
  let active = -1;

  function close() {
    revision += 1;
    options = [];
    active = -1;
    list.hidden = true;
    list.replaceChildren();
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
  close();

  function choose(option) {
    complete(option.name);
    input.dispatchEvent(new Event('input', { bubbles: true }));
    close();
  }

  function highlight(index) {
    active = index;
    [...list.children].forEach((option, index) => option.setAttribute('aria-selected', String(index === active)));
    const option = list.children[active];
    input.setAttribute('aria-activedescendant', option.id);
    option.scrollIntoView({ block: 'nearest' });
  }

  async function update(step = 0) {
    const currentRevision = ++revision;
    try {
      const choices = await (pending ||= load());
      if (currentRevision !== revision || document.activeElement !== input || !input.isConnected) return;
      close();
      options = match(choices);
      if (!options.length) return;
      list.replaceChildren(...options.map((option, index) => {
        const row = node('li', '', node('span', '', option.name));
        if (option.detail) row.append(node('span', 'suggestion-detail', option.detail));
        row.id = list.id + '-' + index;
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', 'false');
        row.addEventListener('pointerdown', event => event.preventDefault());
        row.addEventListener('click', () => choose(option));
        return row;
      }));
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      if (step) highlight(step === 1 ? 0 : options.length - 1);
    } catch (error) {
      if (currentRevision !== revision || !input.isConnected) return;
      pending = undefined;
      close();
      if (error.code === 'project-changed') syncProject();
    }
  }

  for (const event of ['focus', 'input', 'click']) input.addEventListener(event, () => update());
  input.addEventListener('keyup', event => {
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) update();
  });
  input.addEventListener('blur', () => {
    pending = undefined;
    close();
  });
  input.addEventListener('keydown', event => {
    if (event.isComposing) return;
    if (event.key === 'Escape') {
      if (!list.hidden) event.preventDefault();
      close();
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      if (list.hidden) update(step);
      else highlight(active < 0 && step < 0 ? options.length - 1 : (active + step + options.length) % options.length);
    } else if (active >= 0 && (event.key === 'Enter' || (event.key === 'Tab' && !event.shiftKey))) {
      event.preventDefault();
      choose(options[active]);
    }
  });
  return field;
}

function formulaSuggestions(input, context) {
  function tokenAtCursor() {
    const cursor = input.selectionStart;
    if (cursor !== input.selectionEnd) return null;
    const before = input.value.slice(0, cursor);
    // Only complete identifiers outside quoted strings and comments.
    if (!/^(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^"'#])*$/u.test(before)) return null;
    const prefix = before.match(/[\p{ID_Continue}_]*$/u)[0];
    const suffix = input.value.slice(cursor).match(/^[\p{ID_Continue}_]*/u)[0];
    if (prefix + suffix && !/^[\p{ID_Start}_]/u.test(prefix + suffix)) return null;
    return { prefix, start: cursor - prefix.length, end: cursor + suffix.length };
  }

  const scopes = { project: 'Project', database: 'Database', activity: 'Activity' };
  return suggestionField('Formula', input, async () => {
    const { parameters } = await request('parameters/suggestions?' + new URLSearchParams(context()));
    return parameters.map(({ name, amount, scope }) => ({
      name, detail: '= ' + (amount ?? '—') + ' · ' + scopes[scope] + ' parameter',
    }));
  }, choices => {
    const token = tokenAtCursor();
    return token ? choices.filter(choice => choice.name.startsWith(token.prefix)) : [];
  }, name => {
    const token = tokenAtCursor();
    if (token) input.setRangeText(name, token.start, token.end, 'end');
  });
}

function settingCheckbox(label, value) {
  const control = node('input');
  control.type = 'checkbox';
  control.checked = value;
  const field = node('label', 'checkbox-label', control);
  field.append(label);
  return [field, control];
}

const metadataLeadingColumns = ['name', 'database', 'product', 'location', 'type', 'unit'];
const metadataWrappingColumns = new Set(['name', 'product', 'synonyms', 'categories', 'properties']);

function metadataTable(columns, rows, groups, collapsed) {
  const result = table(columns, rows);
  result.classList.add('metadata-table');
  result.tabIndex = 0;
  result.querySelector('table').setAttribute('aria-label', 'Activity metadata');
  const wrapping = columns.flatMap((field, index) => metadataWrappingColumns.has(field) ? [index] : []);
  for (const row of result.querySelector('tbody').rows) {
    for (const index of wrapping) row.cells[index].classList.add('metadata-wrapping');
  }
  addTableGroups(result, groups, collapsed);
  return result;
}

function addTableGroups(result, groups, collapsed) {
  if (!groups.length) return;
  const body = result.querySelector('tbody');
  const dataRows = [...body.rows];
  const entries = [];
  const refresh = () => {
    for (const [row, ancestors] of entries) row.hidden = ancestors.some(key => collapsed.has(key));
  };
  let previous = [];
  groups.forEach((path, index) => {
    const row = dataRows[index];
    const keys = path.map((_, depth) => JSON.stringify(path.slice(0, depth + 1)));
    keys.forEach((key, depth) => {
      if (key === previous[depth]) return;
      const heading = node('tr');
      const cell = node('th', 'row-group');
      cell.scope = 'row';
      cell.colSpan = row.cells.length;
      cell.style.paddingInlineStart = `${17 + 18 * depth}px`;
      const toggle = button(path[depth] || 'Unspecified', () => {
        if (!collapsed.delete(key)) collapsed.add(key);
        updateToggle();
        refresh();
      }, 'text-button');
      const updateToggle = () => {
        toggle.setAttribute('aria-expanded', String(!collapsed.has(key)));
      };
      const marker = node('span', 'metadata-disclosure');
      marker.setAttribute('aria-hidden', 'true');
      toggle.prepend(marker);
      updateToggle();
      cell.append(toggle);
      heading.append(cell);
      body.insertBefore(heading, row);
      entries.push([heading, keys.slice(0, depth)]);
    });
    entries.push([row, keys]);
    previous = keys;
  });
  refresh();
}

function tableColumnOptions(columns, { title, filterLabel, groupLabel, initialFilter, state, hidden, change, render, onColumnChange,
  allowHideAll = false, groupColumns = columns, defaultHidden = [] }) {
  const details = optionDisclosure(title);
  details.classList.add('inventory-column-options');
  const form = node('form', 'project-form');
  const column = node('select');
  const filter = node('input');
  filter.type = 'search';
  const group = node('select');
  group.append(new Option('No grouping', ''), ...groupColumns.map(([field, label]) => new Option(label, field)));
  const columnMenu = node('details', 'metadata-columns', node('summary', '', 'Columns'));
  const choices = node('div', 'metadata-column-options');
  const apply = node('button', 'quiet-button', 'Apply filter');
  apply.type = 'submit';
  const clear = button('Clear filters', async () => {
    if (await change({ filters: new Map() })) filter.value = '';
  });
  const toggles = [];

  for (const [field, label] of columns) {
    column.append(new Option(label, field));
    const [choice, checkbox] = settingCheckbox(label, !hidden.has(field));
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) hidden.delete(field);
      else hidden.add(field);
      updateVisibility();
      refresh();
      render();
    });
    toggles.push(checkbox);
    choices.append(choice);
  }

  function updateVisibility() {
    const last = toggles.filter(input => input.checked).length === 1;
    for (const checkbox of toggles) {
      checkbox.disabled = !allowHideAll && checkbox.checked && last;
    }
  }

  function refresh() {
    const current = state();
    group.value = current.group;
    for (const [index, [field, label]] of columns.entries()) {
      column.options[index].text = current.filters.has(field) ? label + ' (filtered)' : label;
    }
    clear.disabled = !current.filters.size;
    const conditions = [];
    if (current.filters.size) conditions.push(`${current.filters.size} ${current.filters.size === 1 ? 'filter' : 'filters'}`);
    if (group.value) conditions.push(`Grouped by ${group.selectedOptions[0].text}`);
    if (columns.some(([field]) => hidden.has(field) !== defaultHidden.includes(field))) conditions.push('Custom columns');
    describeOptions(details, conditions.join(' · '));
  }

  function setBusy(busy) {
    apply.disabled = group.disabled = busy;
    clear.disabled = busy || !state().filters.size;
  }

  column.value = initialFilter;
  filter.value = state().filters.get(column.value) || '';
  column.addEventListener('change', () => {
    filter.value = state().filters.get(column.value) || '';
    onColumnChange?.(column.value);
  });
  group.addEventListener('change', async () => {
    if (!await change({ group: group.value })) group.value = state().group;
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    const filters = new Map(state().filters);
    if (filter.value) filters.set(column.value, filter.value);
    else filters.delete(column.value);
    change({ filters });
  });
  updateVisibility();
  refresh();
  columnMenu.append(choices);
  const groupField = settingsField(groupLabel, group);
  form.append(settingsField(filterLabel, column), settingsField('Contains', filter), apply, clear, groupField, columnMenu);
  details.append(form);
  return { details, refresh, setBusy, groupField };
}

function localTableOptions(columns, labels, render, { group = '', hidden = [], state = {} } = {}) {
  state.group ??= group;
  state.filters ??= new Map();
  state.hidden ??= new Set(hidden);
  state.collapsed ??= new Map();
  const compile = filters => [...filters].map(([field, term]) => [field, new RegExp(term.replace(/[()]/g, '\\$&'), 'i')]);
  let patterns = compile(state.filters);
  const matches = row => patterns.every(([field, pattern]) => pattern.test(String(row[field] ?? '')));
  const controls = tableColumnOptions(columns, {
    ...labels, initialFilter: state.column || labels.initialFilter || columns[0][0], state: () => state,
    hidden: state.hidden, defaultHidden: hidden, render,
    onColumnChange: column => { state.column = column; },
    change(changes) {
      if (changes.filters) {
        try {
          patterns = compile(changes.filters);
        } catch (error) {
          showMessage('Check the column filter. ' + error.message, true);
          return false;
        }
      }
      if (changes.group !== undefined && changes.group !== state.group) state.collapsed.clear();
      Object.assign(state, changes);
      controls.refresh();
      render();
      return true;
    },
  });
  controls.details.open = Boolean(state.open);
  controls.details.addEventListener('toggle', () => { state.open = controls.details.open; });
  const columnMenu = controls.details.querySelector('.metadata-columns');
  columnMenu.open = Boolean(state.columnsOpen);
  columnMenu.addEventListener('toggle', () => { state.columnsOpen = columnMenu.open; });
  return {
    details: controls.details,
    visibleColumns: () => columns.filter(([field]) => !state.hidden.has(field)),
    filterRows: (rows, entries = row => [row]) => rows.filter(row => !patterns.length || entries(row).some(matches)),
    groupRows(rows, field = state.group) {
      if (!field) return rows;
      const groups = new Map();
      for (const row of rows) {
        const key = row[field] ?? '';
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(row);
      }
      const keys = [...groups.keys()].sort((a, b) => typeof a === 'number' && typeof b === 'number'
        ? a - b : String(a).localeCompare(String(b), undefined, { numeric: true }));
      return keys.flatMap(key => groups.get(key));
    },
    addGroups(grid, rows, section, field = state.group) {
      if (!field) return;
      if (!state.collapsed.has(section)) state.collapsed.set(section, new Set());
      addTableGroups(grid, rows.map(row => [String(row[field] ?? '')]), state.collapsed.get(section));
    },
    group: () => state.group,
  };
}

async function openMetadataStore(sequence) {
  const title = heading('Metadata store', project.project);
  const context = projectContext();
  const controls = node('div');
  const result = node('div');
  const errorNotice = node('p', 'empty');
  errorNotice.setAttribute('role', 'alert');
  errorNotice.hidden = true;
  const retry = button('Retry', () => navigate('metadata'));
  retry.hidden = true;
  view.replaceChildren(title, panel('Activity metadata', [controls, errorNotice, retry, result]));
  const key = openViewKey('Page', 'metadata');
  rememberOpenView('Page', 'metadata', 'Metadata store', () => navigate('metadata'), 'settings');
  const entry = openViews.get(key);
  const state = entry.metadata ||= { filters: new Map(), hidden: new Set(), collapsed: new Set(), group: '', offset: 0 };
  let page;
  let latestRequest = 0;

  function render() {
    const columns = [...metadataLeadingColumns, ...page.columns.filter(field => !metadataLeadingColumns.includes(field))]
      .filter(field => !state.hidden.has(field));
    const positions = columns.map(field => page.columns.indexOf(field));
    const rows = page.rows.map(row => positions.map(index => row[index]));
    result.replaceChildren(rows.length ? metadataTable(columns, rows, page.groups, state.collapsed)
      : node('p', 'empty', 'No Activity metadata matches.'));
    const status = rows.length ? `${page.offset + 1}–${page.offset + rows.length} of ${page.total}` : '0 rows';
    const pagination = node('div', 'pagination', node('span', 'muted', status));
    if (page.total > page.pageSize) {
      const previous = button('Previous', () => load(page.offset - page.pageSize));
      const next = button('Next', () => load(page.offset + page.pageSize));
      previous.disabled = page.offset === 0;
      next.disabled = page.offset + page.rows.length >= page.total;
      pagination.append(previous, next);
    }
    result.append(pagination);
  }

  async function load(offset, { filters = state.filters, group = state.group } = {}) {
    const id = ++latestRequest;
    view.setAttribute('aria-busy', 'true');
    try {
      const query = new URLSearchParams({ ...context, offset, group, filters: JSON.stringify(Object.fromEntries(filters)) });
      const response = await request(`project/metadata?${query}`);
      if (sequence !== viewSequence || id !== latestRequest) return false;
      page = response;
      state.offset = page.offset;
      if (group !== state.group) state.collapsed.clear();
      state.group = group;
      state.filters = filters;
      errorNotice.hidden = true;
      render();
      return true;
    } catch (error) {
      if (sequence !== viewSequence || id !== latestRequest) return false;
      if (error.code === 'project-changed') syncProject();
      else {
        errorNotice.textContent = error.message;
        errorNotice.hidden = false;
        retry.hidden = Boolean(page);
      }
      return false;
    } finally {
      if (sequence === viewSequence && id === latestRequest) view.setAttribute('aria-busy', 'false');
    }
  }

  if (!await load(state.offset)) return;
  const options = tableColumnOptions(page.columns.map(field => [field, field]), {
    title: 'Table options', filterLabel: 'Filter column', groupLabel: 'Group by',
    initialFilter: state.filterColumn || 'name', state: () => state, hidden: state.hidden, render,
    onColumnChange: field => { state.filterColumn = field; },
    async change(changes) {
      if (!await load(0, changes)) return false;
      options.refresh();
      return true;
    },
  });
  controls.append(options.details);
}

async function openSettings(sequence) {
  view.replaceChildren(heading('Settings'));
  view.setAttribute('aria-busy', 'true');
  try {
    const settings = await request('settings');
    if (sequence !== viewSequence) return;
    const form = trackEditorDraft(node('form', 'settings-form'));
    const directory = node('input');
    directory.value = settings.startup.brightway_directory;
    directory.required = true;
    directory.setAttribute('list', 'saved-directories');
    const saved = node('datalist');
    saved.id = 'saved-directories';
    let savedDirectories = new Set(settings.startup.saved_brightway_directories);
    const removedDirectories = new Set();
    let initializationDirectory;
    const initializationNotice = node('p', 'muted', 'Activity Hub will initialize this Brightway directory on the next launch.');
    initializationNotice.hidden = true;
    const preferred = node('select');
    const projectList = async () => {
      const entered = directory.value;
      const params = new URLSearchParams({ directory: entered });
      const state = await request(`settings/projects?${params}`);
      if (directory.value !== entered) return;
      directory.value = state.directory;
      initializationDirectory = state.needsInitialization ? state.directory : undefined;
      initializationNotice.hidden = !state.needsInitialization;
      preferred.replaceChildren(...state.projects.map(name => new Option(name, name)));
      const selected = settings.startup.startup_project;
      if (state.projects.includes(selected)) preferred.value = selected;
      refreshSavedDirectories();
    };
    preferred.append(new Option(settings.startup.startup_project, settings.startup.startup_project));
    const findProjects = () => projectList().catch(error => showMessage(error.message, true));
    const find = button('Find Projects', findProjects);
    const removeSaved = button('Remove saved directory', () => {
      if (!window.confirm('Remove this directory from the saved list?')) return;
      removedDirectories.add(directory.value);
      savedDirectories.delete(directory.value);
      const configured = settings.startup.brightway_directory;
      directory.value = savedDirectories.has(configured) ? configured : savedDirectories.values().next().value;
      resetDirectorySelection();
      findProjects();
    });
    function refreshSavedDirectories() {
      saved.replaceChildren(...Array.from(savedDirectories, path => new Option(path, path)));
      removeSaved.disabled = savedDirectories.size < 2 || !savedDirectories.has(directory.value);
    }
    function resetDirectorySelection() {
      initializationDirectory = undefined;
      initializationNotice.hidden = true;
      refreshSavedDirectories();
    }
    directory.addEventListener('input', resetDirectorySelection);
    refreshSavedDirectories();
    findProjects();
    const start = node('div', 'project-form');
    const startupView = node('select');
    for (const [value, label] of [['overview', 'Overview'], ['databases', 'Databases'], ['categories', 'Impact categories'],
      ['setups', 'Calculation setups'], ['parameters', 'Parameters'], ['outputs', 'Project outputs'], ['settings', 'Settings']]) {
      startupView.append(new Option(label, value));
    }
    startupView.value = startupViewName(settings.startup);
    const shown = new Map(['Databases', 'Impact Categories', 'Calculation Setups'].map(name => [name,
      settingCheckbox(`Show ${name.toLowerCase()} on Overview`, settings.startup.shown_panes.includes(name))]));
    const pages = new Map(Array.from(startupPages, ([name, [, label]]) => [
      name, settingCheckbox(`Open ${label} at startup`, settings.startup.shown_pages.includes(name)),
    ]));
    start.append(settingsField('Brightway data directory', directory), saved, find, removeSaved, initializationNotice,
      settingsField('Startup Project', preferred), settingsField('Startup view', startupView),
      ...Array.from(pages.values(), ([field]) => field),
      ...Array.from(shown.values(), ([field]) => field));

    const appearance = node('div', 'project-form');
    const theme = node('select');
    theme.append(new Option('System', 'default'), new Option('Light', 'light'), new Option('Dark', 'dark'));
    theme.value = settings.appearance.theme;
    const palette = node('select');
    palette.append(...settings.plotPalettes.map(name => new Option(name, name)));
    palette.value = settings.appearance.plot_palette;
    appearance.append(settingsField('Theme', theme), settingsField('Plot palette', palette));
    const panePosition = workspaceChoices(appearance, 'Open views position',
      [['top', 'Top'], ['bottom', 'Bottom'], ['left', 'Left'], ['right', 'Right']], settings.appearance.pane_tab_position);
    const [cards, cardsControl] = settingCheckbox('Show database Activities as cards', settings.appearance.database_products_as_cards);
    appearance.append(cards);

    const cache = node('div', 'project-form');
    const [caching, cacheControl] = settingCheckbox('Cache Activity metadata', settings.metadatastore.caching_enabled);
    const [searching, searchControl] = settingCheckbox('Enable fuzzy search', settings.metadatastore.searcher_enabled);
    const clear = button('Clear metadata cache', async () => {
      try {
        await request('settings/cache', {});
        showMessage('Metadata cache cleared.');
      } catch (error) { showMessage(error.message, true); }
    });
    const inspect = button('Inspect Activity metadata', () => navigate('metadata'));
    inspect.setAttribute('aria-keyshortcuts', 'Control+Shift+M Meta+Shift+M');
    cache.append(caching, searching, clear, inspect);

    const save = node('button', 'primary-button', 'Save settings');
    save.type = 'submit';
    const discard = button('Discard changes', () => openSettings(sequence));
    const defaults = button('Restore defaults', async () => {
      if (!window.confirm('Restore the default appearance, startup, and metadata settings?')) return;
      try {
        applyPreferences(await request('settings', { restoreDefaults: true }), true);
        showMessage('Settings restored.');
        await openSettings(sequence);
      } catch (error) { showMessage(error.message, true); }
    });
    const plugins = node('div', 'project-form');
    const names = node('textarea');
    names.rows = 4;
    names.value = (settings.plugins?.enabled_plugins || []).join('\n');
    plugins.append(settingsField('Enabled Python packages, one per line', names));
    const pluginRows = Object.entries(settings.pluginStatus || {});
    if (pluginRows.length) plugins.append(table(['Package', 'Last startup'], pluginRows));
    const actions = node('div', 'project-form', save);
    actions.append(discard, defaults);
    form.append(panel('Startup', start), panel('Appearance', appearance), panel('Metadata store', cache), panel('Python packages', plugins), actions);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const initializeDirectory = directory.value === initializationDirectory;
      if (initializeDirectory && !window.confirm('Initialize this Brightway data directory on the next launch?')) return;
      save.disabled = true;
      const selected = (savedNames, controls) => [...new Set([...savedNames, ...controls.keys()])]
        .filter(name => !controls.has(name) || controls.get(name)[1].checked);
      try {
        const state = await request('settings', {
          initializeDirectory,
          removeSavedDirectories: [...removedDirectories],
          startup: { brightway_directory: directory.value, startup_project: preferred.value,
            web_view: startupView.value,
            shown_panes: selected(settings.startup.shown_panes, shown),
            shown_pages: selected(settings.startup.shown_pages, pages) },
          appearance: { theme: theme.value, plot_palette: palette.value,
            pane_tab_position: panePosition.value, database_products_as_cards: cardsControl.checked },
          metadatastore: { caching_enabled: cacheControl.checked, searcher_enabled: searchControl.checked },
          plugins: { enabled_plugins: names.value.split(/\n/).map(line => line.trim()).filter(Boolean) },
        });
        setEditorDraft(form, false);
        settings.startup = state.startup;
        savedDirectories = new Set(state.startup.saved_brightway_directories);
        removedDirectories.clear();
        refreshSavedDirectories();
        applyPreferences(state, true);
        showMessage('Settings saved. Startup changes apply the next time the service starts.');
      } catch (error) { showMessage(error.message, true); }
      finally { save.disabled = false; }
    });
    view.append(form);
  } catch (error) {
    if (sequence === viewSequence) showMessage(error.message, true);
  } finally {
    if (sequence === viewSequence) view.setAttribute('aria-busy', 'false');
  }
}

function externalLink(label, url, className = 'quiet-button') {
  const link = node('a', className, label);
  link.href = url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

function backendSelect() {
  const control = node('select');
  control.append(new Option('Functional SQLite', 'functional_sqlite'), new Option('SQLite', 'sqlite'));
  return control;
}

function databaseManager(exportDatabases, importDraft) {
  markNavigation('databases');
  const title = heading('Manage databases', project.project, { label: 'All databases', action: () => navigate('databases') });
  const create = node('form', 'project-form');
  const name = node('input');
  name.required = true;
  const backend = backendSelect();
  const createButton = node('button', 'primary-button', 'Create database');
  createButton.type = 'submit';
  create.append(settingsField('Database name', name), settingsField('Backend', backend), createButton);

  const apply = async (control, values, message) => {
    control.disabled = true;
    try {
      const state = await request('database/manage', { ...projectContext(), ...values });
      updateAfterProjectAction(state, message);
    } catch (error) { showMessage(error.message, true); }
    finally { control.disabled = false; }
  };
  create.addEventListener('submit', event => {
    event.preventDefault();
    apply(createButton, { operation: 'create', name: name.value.trim(), backend: backend.value }, 'Database created.');
  });

  const manage = node('form', 'project-form');
  const source = node('select');
  source.append(...project.databases.map(db => new Option(db.name, db.name)));
  const action = node('select');
  for (const [value, label] of [['duplicate', 'Duplicate'], ['process', 'Process'], ['readonly', 'Set access'], ['relink', 'Relink providers'], ['delete', 'Delete']]) {
    action.append(new Option(label, value));
  }
  const target = node('input');
  const targetField = settingsField('New database name', target);
  const copyBackend = backendSelect();
  const backendField = settingsField('Copy backend', copyBackend);
  const [readonlyField, readonly] = settingCheckbox('Read-only', false);
  const provider = node('select');
  const sourceField = settingsField('Current provider database', provider);
  const replacement = node('select');
  const replacementField = settingsField('Replacement database', replacement);
  const submit = node('button', 'primary-button', 'Apply');
  submit.type = 'submit';
  manage.append(settingsField('Database', source), settingsField('Action', action), targetField, backendField,
    readonlyField, sourceField, replacementField, submit);
  let dependencyRequest = 0;
  const refresh = async () => {
    const sequence = ++dependencyRequest;
    const db = project.databases.find(item => item.name === source.value);
    if (!db) return;
    targetField.hidden = backendField.hidden = action.value !== 'duplicate';
    target.required = action.value === 'duplicate';
    readonlyField.hidden = action.value !== 'readonly';
    sourceField.hidden = replacementField.hidden = action.value !== 'relink';
    readonly.checked = db.readOnly;
    copyBackend.value = ['sqlite', 'functional_sqlite'].includes(db.backend) ? db.backend : 'sqlite';
    submit.disabled = action.value === 'relink';
    if (action.value !== 'relink') return;
    provider.replaceChildren();
    replacement.replaceChildren(...project.databases.map(item => new Option(item.name, item.name)));
    try {
      const { dependencies } = await request('database/dependencies?' + new URLSearchParams({ ...projectContext(), name: db.name }));
      if (sequence !== dependencyRequest) return;
      provider.replaceChildren(...dependencies.map(name => new Option(name, name)));
      submit.disabled = !provider.value || db.readOnly;
    } catch (error) {
      if (sequence === dependencyRequest) showMessage(error.message, true);
    }
  };
  source.addEventListener('change', refresh);
  action.addEventListener('change', refresh);
  refresh();
  manage.addEventListener('submit', event => {
    event.preventDefault();
    const operation = action.value;
    const database = source.value;
    const values = { operation, name: database };
    if (operation === 'delete') {
      if (!window.confirm(`Delete database “${database}” and references to its Activities?`)) return;
      values.confirmed = true;
    } else if (operation === 'duplicate') {
      values.target = target.value.trim();
      values.backend = copyBackend.value;
    } else if (operation === 'relink') {
      values.source = provider.value;
      values.target = replacement.value;
    } else if (operation === 'readonly') values.readOnly = readonly.checked;
    apply(submit, values, 'Database updated.');
  });
  return [title, ...taskForms('Database tasks', [
    ['Create a database', panel('Create a database', create)],
    ['Database actions', panel('Database actions', project.databases.length ? manage :
      node('p', 'empty', 'This Project has no databases.'))],
    ['Import inventory', inventoryImportPanel(importDraft)],
    ['Export inventory', inventoryExportPanel(exportDatabases)],
    ['Import ecoinvent', ecoinventView(true)],
  ], importDraft ? 2 : exportDatabases?.length ? 3 : 0)];
}

function ecoinventView(embedded = false) {
  markNavigation('databases');
  const context = projectContext();
  const title = heading('Import ecoinvent', project.project, { label: 'Manage databases', action: () => navigate('database-manager') });
  const form = node('form', 'project-form');
  const source = node('select');
  source.append(new Option('Remote release', 'remote'), new Option('Local .7z archive', 'local'));
  const username = node('input');
  username.autocomplete = 'username';
  const password = node('input');
  password.type = 'password';
  password.autocomplete = 'current-password';
  const file = node('input');
  file.type = 'file';
  file.accept = '.7z';
  const version = node('select');
  const model = node('select');
  const database = node('input');
  database.required = true;
  const biosphere = node('select');
  biosphere.append(new Option('Import bundled biosphere', ''), ...project.databases.map(db => new Option(db.name, db.name)));
  const newBiosphere = node('input');
  const lcia = node('select');
  const downloadLcia = new Option('Download release workbook', 'remote');
  lcia.append(new Option('Skip impact categories', 'skip'), downloadLcia, new Option('Choose local workbook', 'file'));
  const workbook = node('input');
  workbook.type = 'file';
  workbook.accept = '.xlsx';
  const workbookField = settingsField('LCIA Implementation workbook', workbook);
  const refreshLcia = () => {
    workbook.required = lcia.value === 'file';
    workbookField.hidden = !workbook.required;
  };
  const credentials = () => ({ username: username.value, password: password.value });
  const usernameField = settingsField('ecoinvent username', username);
  const passwordField = settingsField('ecoinvent password', password);
  const fileField = settingsField('Release archive', file);
  const versionField = settingsField('Version', version);
  const modelField = settingsField('System model', model);
  const newBiosphereField = settingsField('New biosphere database name', newBiosphere);
  const refreshModels = async () => {
    model.replaceChildren();
    if (!version.value) return;
    const { models } = await request('ecoinvent/options', { ...credentials(), version: version.value });
    model.replaceChildren(...[...new Set(models)].map(name => new Option(name, name)));
    suggestNames();
  };
  const suggestNames = () => {
    if (version.value && model.value) {
      database.value = `ecoinvent-${version.value}-${model.value}`;
      newBiosphere.value = `biosphere-${version.value}`;
    }
  };
  const loadVersions = button('Load versions', async () => {
    loadVersions.disabled = true;
    try {
      const { versions } = await request('ecoinvent/options', credentials());
      version.replaceChildren(...versions.map(name => new Option(name, name)));
      await refreshModels();
    } catch (error) { showMessage(error.message, true); }
    finally { loadVersions.disabled = false; }
  });
  version.addEventListener('change', () => refreshModels().catch(error => showMessage(error.message, true)));
  model.addEventListener('change', suggestNames);
  const refreshSource = () => {
    const local = source.value === 'local';
    fileField.hidden = !local;
    file.required = local;
    for (const control of [usernameField, passwordField, versionField, modelField, loadVersions]) control.hidden = local;
    version.required = model.required = !local;
    downloadLcia.disabled = local;
    if (local && lcia.value === 'remote') lcia.value = 'skip';
    refreshLcia();
  };
  const refreshBiosphere = () => {
    newBiosphereField.hidden = Boolean(biosphere.value);
    newBiosphere.required = !biosphere.value;
  };
  source.addEventListener('change', refreshSource);
  biosphere.addEventListener('change', refreshBiosphere);
  lcia.addEventListener('change', refreshLcia);
  refreshSource();
  refreshBiosphere();
  file.addEventListener('change', () => {
    const name = file.files[0]?.name;
    if (!name) return;
    database.value = name.replace(/\.7z$/i, '');
    const release = name.match(/ecoinvent[ -]([\d.]+)/i);
    newBiosphere.value = release ? `biosphere-${release[1]}` : 'biosphere';
  });
  const submit = node('button', 'primary-button', 'Start import');
  submit.type = 'submit';
  const impactOptions = optionDisclosure('Impact category workbook', settingsField('Impact categories', lcia), workbookField);
  form.append(settingsField('Release source', source), usernameField, passwordField, loadVersions,
    versionField, modelField, fileField, settingsField('Inventory database name', database),
    settingsField('Biosphere', biosphere), newBiosphereField, impactOptions, submit);
  const refreshImpactSummary = () => {
    describeOptions(impactOptions, lcia.value === 'skip' ? '' : lcia.selectedOptions[0].text);
  };
  lcia.addEventListener('change', refreshImpactSummary);
  source.addEventListener('change', refreshImpactSummary);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    const settings = { ...context, database: database.value, biosphere: biosphere.value || newBiosphere.value,
      importBiosphere: !biosphere.value, lcia: lcia.value };
    const archive = source.value === 'local' ? file.files[0] : null;
    const release = archive ? null : { ...credentials(), version: version.value, model: model.value };
    try {
      if (settings.lcia === 'file') settings.lciaId = (await stageImpactFile(workbook.files[0], context)).id;
      if (archive) {
        await readResponse(await fetch(`/api/ecoinvent/upload?${new URLSearchParams(settings)}`, {
          method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: archive,
        }));
      } else {
        await request('ecoinvent/import', { ...settings, ...release });
      }
      password.value = '';
      navigate('jobs');
    } catch (error) {
      if (settings.lciaId) request('impact-files/discard', { ...context, id: settings.lciaId }).catch(() => {});
      showMessage(error.message, true);
    }
    finally { submit.disabled = false; }
  });
  return embedded ? panel('Import ecoinvent', form) : [title, panel('Release and linking', form)];
}

async function inventoryJobResult(job, element, status) {
  while (job.state === 'running' && element.isConnected) {
    status.textContent = job.progress || 'Preparing inventory…';
    await new Promise(resolve => setTimeout(resolve, 350));
    if (!element.isConnected) return null;
    job = await request(`job?id=${encodeURIComponent(job.id)}`);
  }
  if (!element.isConnected) return null;
  if (job.state !== 'complete') throw new Error(job.error || 'Inventory job cancelled.');
  return job.result;
}

function inventoryImportPanel(draft) {
  const context = projectContext();
  const form = node('form', 'project-form');
  const file = node('input');
  file.type = 'file';
  file.accept = '.xlsx,.bw2package';
  file.required = true;
  const review = node('button', 'primary-button', 'Review file');
  review.type = 'submit';
  form.append(settingsField('Inventory file', file), review);
  const details = node('div');
  let identifier;
  const showDraft = (id, report, settings) => {
    identifier = id;
    const discardDraft = async reviewVersion => {
      await request('database/import/discard', { ...context, id, reviewVersion });
      if (identifier !== id) return;
      identifier = undefined;
      form.reset();
      details.replaceChildren();
    };
    details.replaceChildren(inventoryImportReview(context, id, report, discardDraft, settings));
  };
  file.addEventListener('change', () => details.replaceChildren());
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const selected = file.files[0];
    if (!selected) return;
    review.disabled = file.disabled = true;
    const status = node('p', 'muted', 'Uploading inventory…');
    status.setAttribute('role', 'status');
    try {
      identifier = undefined;
      details.replaceChildren(status);
      const format = selected.name.split('.').pop().toLowerCase();
      const params = new URLSearchParams({ ...context, format });
      const response = await fetch(`/api/database/import/upload-job?${params}`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: selected,
      });
      const result = await inventoryJobResult(await readResponse(response), form, status);
      if (!result) return;
      showDraft(result.importId, result.report);
      details.querySelector('input')?.focus();
    } catch (error) { if (form.isConnected) showMessage(error.message, true); }
    finally { status.remove(); review.disabled = file.disabled = false; }
  });
  const content = node('div');
  content.append(form, details);
  if (draft) showDraft(draft.id, draft.report, draft.settings);
  const section = panel('Import inventory', content);
  section.dataset.inventoryImport = '';
  return section;
}

function inventoryImportReview(context, id, initial, discard, settings = {}) {
  const content = node('div');
  const form = node('form', 'project-form');
  const name = node('input');
  name.value = initial.name;
  name.required = true;
  const providers = new Map();
  let exchangeLinks = new Map((settings.exchangeLinks || []).map(item => [JSON.stringify([item.activity, item.index]), item]));
  let preview = initial.preview;
  let reviewVersion = initial.reviewVersion;
  let busy = false;
  let approved = false;
  const links = node('div', 'project-form');
  const status = node('p', 'muted');
  status.setAttribute('aria-live', 'polite');
  const progress = node('p', 'muted');
  progress.setAttribute('role', 'status');
  progress.hidden = true;
  const missing = node('div');
  const review = node('button', 'quiet-button', 'Validate links');
  review.type = 'submit';
  const commit = button('Import database', async () => {
    if (busy || !approved) return;
    busy = true;
    syncControls();
    try {
      const started = await request('database/import/commit-job', values());
      const installed = await inventoryJobResult(started, form, progress);
      if (!installed) return;
      const state = await request('project');
      if (!form.isConnected) return;
      updateAfterProjectAction(state, 'Inventory imported.');
      openDatabase(installed.database);
    } catch (error) {
      approved = false;
      if (form.isConnected) showMessage(error.message, true);
    } finally {
      busy = false;
      syncControls();
    }
  }, 'primary-button');
  const cancel = button('Cancel import', async () => {
    try { await discard(reviewVersion); }
    catch (error) { showMessage(error.message, true); }
  });
  const values = (changes = exchangeLinks) => ({ ...context, id, reviewVersion, name: name.value.trim(), relink: Object.fromEntries(
    [...providers].filter(([, select]) => select.value).map(([source, select]) => [source, select.value]),
  ), ...(initial.preview ? { preview, exchangeLinks: [...changes.values()], allowNameConflict: true } : {}) });
  const syncControls = () => {
    review.disabled = cancel.disabled = name.disabled = busy;
    commit.disabled = busy || !approved;
    progress.hidden = !busy;
    if (!busy) progress.textContent = '';
    for (const select of providers.values()) select.disabled = busy;
  };
  const showReport = report => {
    const destination = name.value.trim();
    const conflict = report.nameConflict;
    status.textContent = `${report.activities} Activities · ${report.exchanges} exchanges · ${report.unresolvedCount} unresolved links`;
    if (conflict) status.append(` · Database “${destination}” already exists. Choose another name and validate the links.`);
    for (const provider of new Set([...report.providers, ...Object.keys(settings.relink || {})])) {
      if (providers.has(provider) || provider === name.value.trim()) continue;
      const select = node('select');
      select.append(new Option('Choose a provider database', ''),
        ...project.databases.map(db => new Option(db.name, db.name)));
      select.value = settings.relink?.[provider] || '';
      providers.set(provider, select);
      links.append(settingsField(provider, select));
    }
    missing.replaceChildren();
    if (report.unresolved.length) missing.append(table(['Activity', 'Exchange', 'Provider database'],
      report.unresolved.map(row => [row.activity, row.exchange || 'Unknown exchange', row.database])));
    approved = !report.unresolvedCount && !conflict;
    preview = report.preview;
    reviewVersion = report.reviewVersion;
    inspector?.setPreview(preview);
    syncControls();
  };
  const validate = async (proposed = exchangeLinks) => {
    if (busy) return false;
    busy = true;
    approved = false;
    syncControls();
    try {
      const started = await request('database/import/review-job', values(proposed));
      const result = await inventoryJobResult(started, form, progress);
      if (!result) return false;
      exchangeLinks = proposed;
      showReport(result.report);
      return true;
    } catch (error) {
      if (form.isConnected) showMessage(error.message, true);
      return false;
    } finally {
      busy = false;
      syncControls();
    }
  };
  const inspector = initial.preview ? inventoryExcelPreview(context, id, initial.preview, () => exchangeLinks, validate) : null;
  form.addEventListener('input', () => {
    approved = false;
    syncControls();
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    await validate();
  });
  form.append(settingsField('New database name', name), links, review, commit, cancel);
  content.append(form, progress, status, missing);
  if (inspector) content.append(inspector.element);
  showReport(initial);
  return content;
}

function inventoryExcelPreview(context, id, initial, currentLinks, validate) {
  const element = node('details', 'inventory-excel-preview', node('summary', '', 'Preview extracted inventory'));
  const controls = node('div', 'graph-controls');
  const activityScope = node('div', 'graph-controls');
  const columnControls = node('div');
  const feedback = node('p', 'empty');
  feedback.setAttribute('role', 'alert');
  feedback.hidden = true;
  const tableArea = node('div');
  const settings = Object.fromEntries(['activities', 'exchanges'].map(view => [view, {
    column: view === 'activities' ? 'name' : 'activity', group: view === 'activities' ? '' : 'activity',
    filters: new Map(), hidden: new Set(), collapsed: new Set(), sort: '', direction: 'asc',
  }]));
  let preview = initial;
  let view = 'activities';
  let scope;
  let offset = 0;
  let sequence = 0;
  let page;
  let tableOptions;
  let columnSignature;
  const selected = new Map();
  const activeKey = row => JSON.stringify([row.activityCode, row.index]);
  const activities = button('Activities', () => show('activities'));
  const exchanges = button('Exchanges', () => show('exchanges'));
  const [detailsLabel, details] = settingCheckbox('Additional fields', false);
  controls.append(activities, exchanges, detailsLabel);

  const tools = node('div', 'graph-controls');
  const selection = node('span', 'muted');
  selection.setAttribute('role', 'status');
  const [picker, provider] = activityPicker('all', 'Provider Activity');
  const providerForm = node('div', 'project-form inventory-provider-picker');
  providerForm.hidden = true;
  const choose = button('Link selected exchanges', () => {
    providerForm.hidden = false;
    picker.querySelector('input').focus();
  });
  let linking = false;
  const updateSelection = () => {
    selection.textContent = `${selected.size} selected`;
    tools.hidden = view !== 'exchanges';
    choose.disabled = linking || !selected.size;
    restore.disabled = linking || ![...selected.keys()].some(key => currentLinks().has(key));
    clear.disabled = linking || !selected.size;
    applyProvider.disabled = linking || !provider.value || !selected.size;
  };
  const finishLinking = async proposed => {
    linking = true;
    updateSelection();
    if (await validate(proposed)) {
      selected.clear();
      provider.value = '';
      providerForm.hidden = true;
      for (const checkbox of tableArea.querySelectorAll('input[type="checkbox"]')) checkbox.checked = false;
      exchanges.focus();
    }
    linking = false;
    updateSelection();
  };
  const restore = button('Restore selected links', () => {
    const proposed = new Map(currentLinks());
    for (const key of selected.keys()) proposed.delete(key);
    finishLinking(proposed);
  });
  const clear = button('Clear selection', () => {
    selected.clear();
    for (const checkbox of tableArea.querySelectorAll('input[type="checkbox"]')) checkbox.checked = false;
    updateSelection();
  });
  const applyProvider = button('Apply provider', () => {
    if (linking || !provider.value || !selected.size) {
      updateSelection();
      return;
    }
    const proposed = new Map(currentLinks());
    for (const [key, row] of selected) {
      proposed.set(key, { activity: row.activityCode, index: row.index, provider: provider.value });
    }
    finishLinking(proposed);
  }, 'primary-button');
  provider.addEventListener('change', updateSelection);
  tools.append(selection, choose, restore, clear);
  providerForm.append(picker, applyProvider, button('Cancel provider selection', () => {
    providerForm.hidden = true;
    choose.focus();
  }));
  element.append(controls, activityScope, columnControls, feedback, tools, providerForm, tableArea);

  function exchangeSelection(row) {
    const key = activeKey(row);
    const checkbox = node('input');
    checkbox.type = 'checkbox';
    checkbox.checked = selected.has(key);
    checkbox.setAttribute('aria-label', `Select exchange ${row.index + 1} for ${row.activity}`);
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) selected.set(key, row);
      else selected.delete(key);
      updateSelection();
    });
    return checkbox;
  }

  function previewCell(row, field, workbookIndexes) {
    if (field === 'exchanges') {
      const count = button(String(row.exchanges), () => show('exchanges', row), 'text-button');
      count.setAttribute('aria-label', `Preview exchanges for ${row.name}`);
      return count;
    }
    if (workbookIndexes.has(field)) return node('span', 'inventory-workbook-field', row.details[workbookIndexes.get(field)]);
    return row[field];
  }

  function configureColumns(columns) {
    const signature = JSON.stringify([view, columns]);
    if (signature === columnSignature) {
      tableOptions.refresh();
      return;
    }
    const state = settings[view];
    const activities = view === 'activities';
    const term = activities ? 'Activity' : 'exchange';
    const options = tableColumnOptions(columns, {
      title: activities ? 'Activity preview table options' : 'Exchange preview table options',
      filterLabel: `Filter ${term} column`, groupLabel: activities ? 'Group Activities by' : 'Group exchanges by',
      initialFilter: state.column, state: () => state, hidden: state.hidden,
      onColumnChange: column => { state.column = column; },
      render: draw,
      async change(changes) {
        const next = { ...state, ...changes };
        if (next.group !== state.group) next.collapsed = new Set();
        options.setBusy(true);
        try { return await render(next, 0); }
        finally { options.setBusy(false); }
      },
    });
    options.details.open = Boolean(state.open);
    options.details.addEventListener('toggle', () => { state.open = options.details.open; });
    const visibility = options.details.querySelector('.metadata-columns');
    visibility.open = Boolean(state.columnsOpen);
    visibility.addEventListener('toggle', () => { state.columnsOpen = visibility.open; });
    columnControls.replaceChildren(options.details);
    columnSignature = signature;
    tableOptions = options;
  }

  function draw(focusSort) {
    if (!page) return;
    const state = settings[view];
    const columns = page.columns.filter(([field]) => !state.hidden.has(field));
    const workbookIndexes = new Map(page.fields.map((label, index) => [`detail:${label}`, index]));
    const exchangeView = view === 'exchanges';
    const leading = exchangeView ? ['Select'] : [];
    const headers = columns.map(([field, label]) => button(label, () => {
      const direction = state.sort === field && state.direction === 'asc' ? 'desc' : 'asc';
      render({ ...state, sort: field, direction }, 0, field);
    }, 'text-button'));
    const grid = table([...leading, ...headers], page.rows.map(row => [
      ...(exchangeView ? [exchangeSelection(row)] : []),
      ...columns.map(([field]) => previewCell(row, field, workbookIndexes)),
    ]));
    let focus;
    for (const [index, [field]] of columns.entries()) {
      const header = headers[index];
      if (field === focusSort) focus = header;
      if (field === state.sort) {
        header.parentElement.setAttribute('aria-sort', state.direction === 'asc' ? 'ascending' : 'descending');
        const arrow = node('span', '', state.direction === 'asc' ? ' ↑' : ' ↓');
        arrow.setAttribute('aria-hidden', 'true');
        header.append(arrow);
      }
      if (['amount', 'exchanges', 'unlinked'].includes(field)) {
        header.parentElement.classList.add('numeric');
        for (const row of grid.querySelector('tbody').rows) row.cells[index + leading.length].classList.add('numeric');
      }
    }
    addTableGroups(grid, page.groups, state.collapsed);
    grid.tabIndex = 0;
    grid.setAttribute('role', 'region');
    grid.setAttribute('aria-label', exchangeView ? 'Extracted exchanges' : 'Extracted Activities');
    if (!page.total) {
      const description = state.filters.size ? `No ${view} match these filters.` : `No ${view} to preview.`;
      tableArea.replaceChildren(grid, node('p', 'empty', description));
    } else {
      const previous = button('Previous preview page', () => render(state, Math.max(0, offset - page.limit)));
      previous.disabled = page.offset === 0;
      const next = button('Next preview page', () => render(state, offset + page.limit));
      next.disabled = page.offset + page.rows.length >= page.total;
      const count = node('span', 'muted', `${page.offset + 1}–${page.offset + page.rows.length} of ${page.total}`);
      const pagination = node('div', 'pagination', count);
      pagination.append(previous, next);
      tableArea.replaceChildren(grid, pagination);
    }
    focus?.focus({ preventScroll: true });
  }

  async function render(state = settings[view], start = offset, focusSort) {
    if (!element.open) return false;
    const current = ++sequence;
    tableArea.setAttribute('aria-busy', 'true');
    try {
      const result = await request('database/import/preview', {
        ...context, id, preview, view, offset: start, activity: scope?.code, details: details.checked,
        filters: Object.fromEntries(state.filters), group: state.group, sort: state.sort, direction: state.direction,
      });
      if (sequence !== current || !element.isConnected) return false;
      Object.assign(settings[view], state);
      page = result;
      offset = result.offset;
      feedback.hidden = true;
      configureColumns(result.columns);
      draw(focusSort);
      return true;
    } catch (error) {
      if (sequence === current && element.isConnected) {
        feedback.textContent = error.message;
        feedback.hidden = false;
      }
      return false;
    } finally {
      if (sequence === current) tableArea.setAttribute('aria-busy', 'false');
    }
  }

  function resetTable() {
    offset = 0;
    page = undefined;
    columnSignature = undefined;
    feedback.hidden = true;
    columnControls.replaceChildren();
    tableArea.replaceChildren();
    render();
  }

  function show(next, activity) {
    view = next;
    scope = activity;
    activities.setAttribute('aria-pressed', String(view === 'activities'));
    exchanges.setAttribute('aria-pressed', String(view === 'exchanges'));
    activityScope.replaceChildren();
    if (scope) activityScope.append(node('span', 'muted', `Exchanges for ${scope.name}`),
      button('Show all exchanges', () => show('exchanges')));
    providerForm.hidden = true;
    updateSelection();
    resetTable();
  }
  element.addEventListener('toggle', () => { if (element.open) render(); });
  details.addEventListener('change', () => {
    if (!details.checked) {
      for (const [kind, state] of Object.entries(settings)) {
        for (const field of state.filters.keys()) if (field.startsWith('detail:')) state.filters.delete(field);
        for (const field of state.hidden) if (field.startsWith('detail:')) state.hidden.delete(field);
        if (state.sort.startsWith('detail:')) state.sort = '';
        if (state.group.startsWith('detail:')) {
          state.group = kind === 'activities' ? '' : 'activity';
          state.collapsed.clear();
        }
        if (state.column.startsWith('detail:')) state.column = kind === 'activities' ? 'name' : 'activity';
      }
    }
    resetTable();
  });
  show('activities');
  return { element, setPreview(version) {
    if (version === preview) return;
    preview = version;
    render();
  } };
}

function inventoryExportPanel(preselected = []) {
  const context = projectContext();
  const form = node('form', 'project-form');
  const database = node('select');
  database.multiple = true;
  database.required = true;
  database.size = Math.max(2, Math.min(6, project.databases.length));
  database.append(...project.databases.map((db, index) => new Option(db.name, db.name, false,
    preselected.length ? preselected.includes(db.name) : index === 0)));
  const format = node('select');
  format.append(new Option('Excel (.xlsx)', 'xlsx'), new Option('Brightway package (.bw2package)', 'bw2package'));
  const submit = node('button', 'primary-button', 'Start export');
  submit.type = 'submit';
  form.append(settingsField('Databases to export', database), settingsField('File format', format), submit);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const sequence = viewSequence;
    const databases = [...database.selectedOptions].map(option => option.value);
    const values = { ...context, databases, format: format.value };
    submit.disabled = true;
    try {
      try {
        await request('database/export/job', values);
      } catch (error) {
        if (error.code !== 'package-parameters') throw error;
        if (sequence !== viewSequence || !window.confirm(error.message)) return;
        await request('database/export/job', { ...values, confirmed: true });
      }
      if (sequence === viewSequence) {
        navigate('jobs');
        showMessage('Inventory export started.');
      }
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  const section = panel('Export inventory', project.databases.length ? form : node('p', 'empty', 'This Project has no databases.'));
  section.dataset.inventoryExport = '';
  return section;
}

async function finishUpdateCheck(state, route) {
  while (state.state === 'checking') {
    await new Promise(resolve => setTimeout(resolve, 400));
    state = await request(route);
  }
  return state;
}

function dismissUpdateNotice() {
  updateNoticeDismissed = true;
  releaseNotice.hidden = true;
}

releaseChannel.addEventListener('message', dismissUpdateNotice);

function showUpdateOffer(container, result) {
  const actions = node('div', 'release-actions');
  const summary = node('p', '', `Activity Hub ${result.latest_display} is available. You’re using ${result.current_display}.`);
  summary.setAttribute('role', 'status');
  if (result.release_page_url) actions.append(externalLink('Open release page', result.release_page_url));
  else if (result.upgrade_command) actions.append(node('code', '', result.upgrade_command), button('Copy update command', async () => {
    try {
      await copyText(Promise.resolve(result.upgrade_command));
      showMessage('Update command copied.');
    } catch (error) { showMessage(error.message, true); }
  }));
  let dismissing = false;
  const dismiss = async action => {
    if (dismissing) return;
    dismissing = true;
    try {
      await request('updates/dismiss', { action, version: result.latest_base });
      container.hidden = true;
      dismissUpdateNotice();
      releaseChannel.postMessage('dismissed');
    } catch (error) { showMessage(error.message, true); }
    finally { dismissing = false; }
  };
  actions.append(button('Skip this version', () => dismiss('skip')), button('Remind me later', () => dismiss('later')));
  container.replaceChildren(summary, actions);
  container.hidden = false;
}

async function showStartupUpdate() {
  try {
    const route = 'updates?source=startup';
    const update = await finishUpdateCheck(await request(route), route);
    if (update.notify && !updateNoticeDismissed && !view.querySelector('.help-update-result:not([hidden]) .release-actions')) {
      showUpdateOffer(releaseNotice, update.result);
    }
  } catch {
    // Help can retry an automatic check that could not reach the service.
  }
}

async function openHelp(sequence) {
  view.replaceChildren(heading('Help'));
  view.setAttribute('aria-busy', 'true');
  try {
    const info = await request('about');
    if (sequence !== viewSequence) return;
    const details = node('dl', 'help-metadata');
    for (const [name, value] of Object.entries({ Version: info.version, Channel: info.channel, ...info.libraries })) {
      details.append(node('dt', '', name), node('dd', '', value));
    }
    const links = node('div', 'help-links');
    for (const [name, url] of Object.entries(info.links)) links.append(externalLink(name, url));
    const outcome = node('div', 'help-update-result');
    outcome.hidden = true;
    const check = button('Check for updates', async () => {
      check.disabled = true;
      const status = node('p', 'muted', 'Checking for updates…');
      status.setAttribute('role', 'status');
      outcome.replaceChildren(status);
      outcome.hidden = false;
      try {
        const { result } = await finishUpdateCheck(await request('updates', {}), 'updates');
        if (sequence !== viewSequence) return;
        if (result.update_available) {
          releaseNotice.hidden = true;
          showUpdateOffer(outcome, result);
        }
        else status.textContent = result.error ? 'Could not check for updates. Try again later.' :
          result.current_base === '0.0.0' ? 'This development build has no release version.' : 'Activity Hub is up to date.';
      } catch (error) { if (sequence === viewSequence) status.textContent = error.message; }
      finally { check.disabled = false; }
    }, 'primary-button');
    view.append(panel('About Activity Hub', [details, outcome], check), panel('Resources', links));
  } catch (error) {
    if (sequence === viewSequence) showMessage(error.message, true);
  } finally {
    if (sequence === viewSequence) view.setAttribute('aria-busy', 'false');
  }
}

async function confirmProjectChange(action) {
  await draftRequest;
  try {
    return await action(false);
  } catch (error) {
    if (error.code !== 'project-drafts') throw error;
    if (!window.confirm(error.message)) return undefined;
    return action(true);
  }
}

function updateAfterProjectAction(state, feedback) {
  if (!state) return;
  setProject(state);
  projectChannel.postMessage(state.revision);
  showMessage(feedback || '');
}

async function reloadProject() {
  const context = projectContext();
  try {
    const state = await confirmProjectChange(discardDrafts => request('project/reload', { ...context, discardDrafts }));
    updateAfterProjectAction(state, 'Project reloaded.');
  } catch (error) {
    if (error.code === 'project-changed') await syncProject();
    showMessage(error.message, true);
  }
}

function projectRestoreStarted(sequence) {
  if (sequence !== viewSequence) return;
  navigate('jobs');
  showMessage('Project restore preparation started.');
}

async function openProjectRestore(job, sequence) {
  markNavigation('jobs');
  const context = projectContext();
  const title = heading('Review Project restore', project.project, { label: 'Jobs', action: () => navigate('jobs') });
  view.replaceChildren(title);
  showMessage('');
  try {
    const { result } = await request(`job?id=${encodeURIComponent(job.id)}`);
    if (sequence !== viewSequence) return;
    if (!result || result.restoredProject) return navigate('jobs');
    const form = node('form', 'project-form');
    const name = node('input');
    name.required = true;
    name.value = result.name;
    const [activation, activate] = settingCheckbox('Open Project after import', result.activate);
    const apply = node('button', 'primary-button', 'Restore Project');
    apply.type = 'submit';
    form.append(settingsField('Restore as', name), activation, apply);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      apply.disabled = true;
      const options = { ...context, id: job.id, name: name.value.trim(), activate: activate.checked };
      try {
        const state = await confirmProjectChange(discardDrafts => request('project/restore/finish', { ...options, discardDrafts }));
        updateAfterProjectAction(state, 'Project restored.');
      } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
      finally { apply.disabled = false; }
    });
    view.append(panel('Prepared Project', [node('p', 'muted', `Archive Project: ${result.original}`), form]));
    name.focus();
  } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
}

function projectManagementTable(columns, labels, getRows, { selection, action, display = {} } = {}) {
  const results = node('div', 'project-table-results');
  const content = node('div');
  const collator = new Intl.Collator(undefined, { sensitivity: 'base' });
  const pageSize = 50;
  let page = 0;
  let sortedBy = columns[0][0];
  let ascending = true;
  const options = localTableOptions(columns, labels, () => { page = 0; render(); });
  const count = node('span', 'muted');
  count.setAttribute('role', 'status');
  function movePage(event, change) {
    if (event.currentTarget.getAttribute('aria-disabled') === 'true') return;
    page += change;
    render();
  }
  const previous = button('Previous page', event => movePage(event, -1));
  const next = button('Next page', event => movePage(event, 1));
  const pagination = node('div', 'pagination', count);
  pagination.append(previous, next);
  results.append(content, pagination);

  function render(focus = false) {
    const visible = options.visibleColumns();
    const headers = visible.map(([field, label]) => button(label, () => {
      ascending = sortedBy === field ? !ascending : true;
      sortedBy = field;
      page = 0;
      render(true);
    }));
    const rows = options.filterRows(getRows()).sort((a, b) =>
      (ascending ? 1 : -1) * collator.compare(a[sortedBy], b[sortedBy]));
    const ordered = options.groupRows(rows);
    page = Math.max(0, Math.min(page, Math.ceil(ordered.length / pageSize) - 1));
    const start = page * pageSize;
    const pageRows = ordered.slice(start, start + pageSize);
    const grid = table([
      ...(selection ? ['Select'] : []), ...headers, ...(action ? ['Actions'] : []),
    ], pageRows.map(row => [
      ...(selection ? [selection(row)] : []),
      ...visible.map(([field]) => display[field] ? display[field](row) : row[field]),
      ...(action ? [action(row)] : []),
    ]));
    for (const [index, [field]] of visible.entries()) {
      const header = headers[index];
      header.parentElement.dataset.column = field;
      if (field === sortedBy) {
        header.parentElement.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
        const direction = node('span', '', ascending ? ' ↑' : ' ↓');
        direction.setAttribute('aria-hidden', 'true');
        header.append(direction);
      }
    }
    options.addGroups(grid, pageRows, 'rows');
    pagination.hidden = ordered.length <= pageSize;
    count.textContent = rows.length
      ? `${(start + 1).toLocaleString()}–${(start + pageRows.length).toLocaleString()} of ${ordered.length.toLocaleString()} rows`
      : '0 rows';
    previous.setAttribute('aria-disabled', String(start === 0));
    next.setAttribute('aria-disabled', String(start + pageRows.length === ordered.length));
    content.replaceChildren(grid);
    if (!rows.length) content.append(node('p', 'empty', labels.empty));
    if (focus) headers[visible.findIndex(([field]) => field === sortedBy)]?.focus();
  }

  render();
  return { controls: options.details, results, render };
}

const projectSelectLimit = 500;

function projectNameSuggestions(label, input, choose) {
  return suggestionField(label, input, () => project.projects, names => {
    const query = input.value.trim().toLowerCase();
    const suggestions = [];
    for (const name of names) {
      if (!name.toLowerCase().includes(query)) continue;
      suggestions.push({ name });
      if (suggestions.length === 20) break;
    }
    return suggestions;
  }, choose);
}

function projectSourceField(label) {
  if (project.projects.length <= projectSelectLimit) {
    const control = node('select');
    control.append(...project.projects.map(name => new Option(name, name)));
    control.value = project.project;
    return [settingsField(label, control), control];
  }
  const control = node('input');
  control.type = 'search';
  control.required = true;
  control.value = project.project;
  control.addEventListener('input', () => {
    control.setCustomValidity(project.projects.includes(control.value) ? '' : 'Choose a registered Project.');
  });
  const field = projectNameSuggestions(label, control, name => { control.value = name; });
  return [field, control];
}

function projectTemplatePanels() {
  let localEntries = [];
  let remoteEntries = [];
  const local = node('div');
  const save = node('form', 'project-form');
  const [sourceLabel, templateSource] = projectSourceField('Source Project');
  const templateName = node('input');
  templateName.required = true;
  const templateLabel = node('label', '', 'Template name');
  templateLabel.append(templateName);
  const saveButton = node('button', 'quiet-button', 'Save Project as template');
  saveButton.type = 'submit';
  save.append(sourceLabel, templateLabel, saveButton);
  const use = node('form', 'project-form');
  const templates = node('select');
  const useTemplateLabel = node('label', '', 'Local template');
  useTemplateLabel.append(templates);
  const localName = node('input');
  localName.placeholder = 'Use name from template';
  const localLabel = node('label', '', 'New Project name');
  localLabel.append(localName);
  const useButton = node('button', 'primary-button', 'Prepare local template');
  useButton.type = 'submit';
  useButton.disabled = true;
  use.append(useTemplateLabel, localLabel, useButton);
  const showTemplates = data => {
    const current = templates.value;
    localEntries = data.entries;
    templates.replaceChildren(...data.templates.map(name => new Option(name, name)));
    if (!data.templates.length) templates.append(new Option('No local templates', ''));
    if (data.templates.includes(current)) templates.value = current;
    useButton.disabled = !data.templates.length;
    inventory.render();
  };
  save.addEventListener('submit', async event => {
    event.preventDefault();
    saveButton.disabled = true;
    try {
      showTemplates(await request('project/templates', {
        ...projectContext(), sourceProject: templateSource.value, name: templateName.value,
      }));
      templateName.value = '';
      showMessage('Project template saved.');
    } catch (error) { showMessage(error.message, true); }
    finally { saveButton.disabled = false; }
  });
  use.addEventListener('submit', async event => {
    event.preventDefault();
    const sequence = viewSequence;
    const options = { ...projectContext(), template: templates.value, name: localName.value.trim() };
    useButton.disabled = true;
    try {
      await request('project/from-template/job', options);
      projectRestoreStarted(sequence);
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
    finally { useButton.disabled = false; }
  });
  local.append(save, use);

  const remote = node('div');
  const address = node('form', 'project-form');
  const base = node('input');
  base.type = 'url';
  base.value = 'https://files.brightway.dev/';
  base.required = true;
  const baseLabel = node('label', '', 'Catalogue address');
  baseLabel.append(base);
  const catalogue = node('input');
  catalogue.value = 'projects-config.json';
  catalogue.required = true;
  const catalogueLabel = node('label', '', 'Catalogue filename');
  catalogueLabel.append(catalogue);
  const load = node('button', 'quiet-button', 'Load catalogue');
  load.type = 'submit';
  address.append(baseLabel, catalogueLabel, load);
  const remoteImport = node('form', 'project-form');
  const remoteOptions = node('select');
  const remoteLabel = node('label', '', 'Remote Project');
  remoteLabel.append(remoteOptions);
  const remoteName = node('input');
  remoteName.placeholder = 'Use name from archive';
  const remoteNameLabel = node('label', '', 'New Project name');
  remoteNameLabel.append(remoteName);
  const [remoteActivationField, activateRemote] = settingCheckbox('Open Project after import', true);
  const importButton = node('button', 'primary-button', 'Prepare remote Project');
  importButton.type = 'submit';
  remoteImport.hidden = true;
  remoteImport.append(remoteLabel, remoteNameLabel, remoteActivationField, importButton);
  let selectedSource;
  address.addEventListener('submit', async event => {
    event.preventDefault();
    load.disabled = true;
    remoteImport.hidden = true;
    const current = remoteOptions.value;
    selectedSource = undefined;
    remoteOptions.replaceChildren();
    remoteEntries = [];
    inventory.render();
    try {
      const source = { base: base.value.trim(), catalogue: catalogue.value.trim() };
      const data = await request(`project/remote?${new URLSearchParams(source)}`);
      selectedSource = source;
      remoteEntries = data.entries;
      remoteOptions.replaceChildren(...data.templates.map(name => new Option(name, name)));
      if (data.templates.includes(current)) remoteOptions.value = current;
      remoteImport.hidden = !data.templates.length;
      inventory.render();
      showMessage(data.templates.length ? '' : 'The catalogue has no Projects.');
    } catch (error) { showMessage(error.message, true); }
    finally { load.disabled = false; }
  });
  remoteImport.addEventListener('submit', async event => {
    event.preventDefault();
    if (!selectedSource || !remoteOptions.value) return;
    const sequence = viewSequence;
    importButton.disabled = true;
    const options = { ...projectContext(), ...selectedSource, template: remoteOptions.value,
      name: remoteName.value.trim(), activate: activateRemote.checked };
    try {
      await request('project/remote/job', options);
      projectRestoreStarted(sequence);
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
    finally { importButton.disabled = false; }
  });
  remote.append(address, remoteImport);
  const inventory = projectManagementTable([['name', 'Template'], ['path', 'Archive path'], ['source', 'Source']], {
    title: 'Template table options', filterLabel: 'Filter template column', groupLabel: 'Group templates by',
    empty: 'No templates to display.',
  }, () => [...localEntries, ...remoteEntries].map(entry => ({ ...entry, source: entry.remote ? 'Remote' : 'Local' })), {
    display: {
      path: ({ path }) => node('span', 'project-template-path', path),
    },
    action: ({ name, remote, source }) => {
      const choose = button('Use template', () => {
        const select = remote ? remoteOptions : templates;
        select.value = name;
        select.focus();
      });
      choose.setAttribute('aria-label', `Use ${source.toLowerCase()} template ${name}`);
      return choose;
    },
  });
  request('project/templates').then(showTemplates).catch(error => showMessage(error.message, true));
  return [panel('Available templates', [inventory.controls, inventory.results]),
    panel('Project templates', local), panel('Remote projects', remote)];
}

function projectManager() {
  const title = heading('Manage Projects', project.directory);
  const reload = button('Reload Project', reloadProject);
  reload.setAttribute('aria-keyshortcuts', 'F5');
  const create = node('form', 'project-form');
  const projectName = node('input');
  projectName.required = true;
  const nameLabel = node('label', '', 'New Project name');
  nameLabel.append(projectName);
  const operation = node('select');
  operation.append(new Option('Create empty Project', 'create'), new Option('Duplicate existing Project', 'duplicate'));
  operation.setAttribute('aria-label', 'Project action');
  const [duplicateLabel, duplicateSource] = projectSourceField('Project to duplicate');
  duplicateLabel.hidden = true;
  duplicateSource.disabled = true;
  operation.addEventListener('change', () => {
    duplicateLabel.hidden = duplicateSource.disabled = operation.value !== 'duplicate';
  });
  const createButton = node('button', 'primary-button', 'Continue');
  createButton.type = 'submit';
  create.append(nameLabel, operation, duplicateLabel, createButton);
  create.addEventListener('submit', async event => {
    event.preventDefault();
    createButton.disabled = true;
    const options = { ...projectContext(), operation: operation.value, name: projectName.value };
    if (operation.value === 'duplicate') options.sourceProject = duplicateSource.value;
    try {
      const state = await confirmProjectChange(discardDrafts => request('project/manage', { ...options, discardDrafts }));
      updateAfterProjectAction(state, 'Project opened.');
    } catch (error) { showMessage(error.message, true); }
    finally { createButton.disabled = false; }
  });

  const files = node('div', 'project-files');
  const backup = button('Start Project backup', async () => {
    const sequence = viewSequence;
    backup.disabled = true;
    try {
      await request('project/backup', projectContext());
      if (sequence === viewSequence) {
        navigate('jobs');
        showMessage('Project backup started.');
      }
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
    finally { backup.disabled = false; }
  });
  const restore = node('form', 'project-form');
  const archive = node('input');
  archive.type = 'file';
  archive.accept = '.tar.gz,.tgz,application/gzip';
  archive.required = true;
  const archiveLabel = node('label', '', 'Brightway Project backup');
  archiveLabel.append(archive);
  const destination = node('input');
  destination.placeholder = 'Use name from archive';
  const destinationLabel = node('label', '', 'Restore as');
  destinationLabel.append(destination);
  const [restoreActivationField, activateRestored] = settingCheckbox('Open Project after import', true);
  const importButton = node('button', 'primary-button', 'Prepare backup restore');
  importButton.type = 'submit';
  restore.append(archiveLabel, destinationLabel, restoreActivationField, importButton);
  restore.addEventListener('submit', async event => {
    event.preventDefault();
    const sequence = viewSequence;
    const file = archive.files[0];
    if (!file) return;
    importButton.disabled = true;
    const options = { ...projectContext(), name: destination.value.trim(), activate: activateRestored.checked };
    try {
      const params = new URLSearchParams(options);
      await readResponse(await fetch(`/api/project/restore/job?${params}`, {
        method: 'POST', body: file,
        headers: { Authorization: `Bearer ${token || ''}`, 'Content-Type': 'application/gzip' },
      }));
      projectRestoreStarted(sequence);
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
    finally { importButton.disabled = false; }
  });
  files.append(backup, restore);

  const migration = [];
  if (project.legacy) {
    const explanation = node('p', 'empty', `${project.project} uses Brightway Legacy. Download a Project backup before migrating it to Brightway 2.5.`);
    const migrate = button('Migrate active Project', async () => {
      const options = { ...projectContext(), confirmed: true };
      if (!window.confirm(`Migrate Project “${options.project}” to Brightway 2.5?`)) return;
      migrate.disabled = true;
      try {
        showMessage('Migrating Project…');
        const state = await confirmProjectChange(discardDrafts => request('project/migrate', { ...options, discardDrafts }));
        updateAfterProjectAction(state, state && 'Project migrated.');
      } catch (error) { showMessage(error.message, true); }
      finally { migrate.disabled = false; }
    }, 'primary-button');
    const controls = node('div', 'project-form', migrate);
    const content = node('div', '', explanation);
    content.append(controls);
    migration.push(panel('Brightway Legacy migration', content));
  }

  const remove = node('form', 'project-form');
  const permanent = node('input');
  permanent.type = 'checkbox';
  const mode = node('label', 'checkbox-label', permanent);
  mode.append('Delete Project data from disk');
  const removeButton = node('button', 'quiet-button danger-button', 'Remove selected Projects');
  removeButton.disabled = true;
  removeButton.type = 'submit';
  const selected = new Set();
  const batchActions = tableBatchActions(mode, removeButton);
  remove.append(batchActions.element);
  const columns = [['name', 'Project'], ['version', 'Brightway version'], ['directory', 'Data directory']];
  let removing = false;
  const registry = projectManagementTable(columns, {
    title: 'Project table options', filterLabel: 'Filter Project column', groupLabel: 'Group Projects by',
    empty: 'No Projects match these filters.',
  }, () => project.projectDetails, {
    selection: ({ name }) => {
      const checkbox = node('input');
      checkbox.type = 'checkbox';
      checkbox.setAttribute('aria-label', `Select Project ${name}`);
      checkbox.checked = selected.has(name);
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) selected.add(name);
        else selected.delete(name);
        removeButton.disabled = removing || !selected.size;
        batchActions.update(selected.size);
      });
      return checkbox;
    },
    display: {
      name: ({ name }) => {
        const label = node('span', 'registered-project-name', name);
        if (name === project.project) label.append(node('small', '', 'Active'));
        if (name === project.startupProject) label.append(node('small', '', 'Startup'));
        return label;
      },
      directory: ({ directory }) => {
        const split = Math.max(directory.lastIndexOf('/'), directory.lastIndexOf('\\')) + 1;
        const path = node('span', 'registered-project-path');
        path.title = directory;
        path.append(node('span', 'registered-project-parent', directory.slice(0, split)),
          node('span', 'registered-project-folder', directory.slice(split)));
        return path;
      },
    },
  });
  registry.results.classList.add('registered-projects');
  remove.addEventListener('submit', async event => {
    event.preventDefault();
    const names = [...selected];
    if (removing || !names.length) return;
    const deleteData = permanent.checked;
    const action = deleteData ? 'Permanently delete these Projects and their data?' : 'Remove these Projects from the list?';
    const confirm = names.length === 1 ? (deleteData ? `Permanently delete Project “${names[0]}” and its data?`
      : `Remove Project “${names[0]}” from the list?`) : `${action}\n\n${names.join('\n')}`;
    if (!window.confirm(confirm)) return;
    removing = true;
    removeButton.disabled = true;
    const options = { ...projectContext(), operation: 'delete', names, deleteData, confirmed: true };
    try {
      const state = await confirmProjectChange(discardDrafts => request('project/manage', { ...options, discardDrafts }));
      updateAfterProjectAction(state, names.length === 1 ? 'Project removed.' : `${names.length} Projects removed.`);
    } catch (error) {
      await syncProject();
      showMessage(error.message, true);
    } finally {
      removing = false;
      removeButton.disabled = !selected.size;
    }
  });
  return [title, panel('Registered Projects', [registry.controls, registry.results, remove], reload), panel('Create or duplicate', create),
    panel('Project backups', files), ...migration, ...projectTemplatePanels()];
}

function outputMetadata(output) {
  const metadata = node('dl', 'output-metadata');
  for (const [label, value] of Object.entries({ Project: output.project, 'Tool version': output.version, ...output.provenance })) {
    metadata.append(node('dt', '', label), node('dd', '', typeof value === 'string' ? value : JSON.stringify(value)));
  }
  return metadata;
}

async function openSavedReport(id, fromJobs = false) {
  const sequence = ++viewSequence;
  const params = new URLSearchParams(location.search);
  view.setAttribute('aria-busy', 'true');
  try {
    const query = new URLSearchParams({ ...projectContext(), id });
    const report = await request(`output?${query}`);
    if (sequence !== viewSequence) return;
    const tool = report.workspace.toLowerCase();
    const recognised = Object.hasOwn(workspacePages, tool);
    const { result } = report;
    const actions = node('div', 'graph-controls');
    if (fromJobs) actions.append(button('Back to Jobs', () => navigate('jobs')));
    if (recognised) {
      actions.append(button('Project outputs', () => navigate('outputs')),
        button(`Open ${report.workspace} inputs`, () => tool === 'edges'
          ? openEdges(undefined, { showSetup: true }) : workspacePages[tool]()));
    }
    const source = report.provenance['Source package output'];
    if ((tool === 'trails' || tool === 'pathways') && source) actions.append(button('Open source package', () =>
      openPackage(report.workspace, { output: source, release: report.provenance.ecoinvent_version })));
    actions.append(outputDownload(id, `${safeFilename(report.title)}.json`));
    const details = node('details', 'output-record');
    details.append(node('summary', '', 'Provenance'), outputMetadata(report));
    let content;
    let saved;
    let resultAddress;
    if (result.results && tool === 'edges') {
      const initial = params.get('report') === id ? Object.fromEntries(['case', 'geography', 'region']
        .map(key => [key, params.get(key)])) : {};
      content = edgesResults(result, { initial, onChange: selection => {
        resultAddress = edgesReportAddress(id, report.project, selection);
        if (saved?.isConnected) history.replaceState(null, '', resultAddress);
      } });
    }
    else if (result.results) content = edgesResults(result);
    else if (tool === 'pathways' && result.assessment) content = pathwaysOutput(result, id, report.chartState);
    else if (result.tables) content = workspaceTables(result);
    else if (report.kind === 'Import receipt') content = receiptDetails(result);
    else content = node('pre', 'output-json', JSON.stringify(result, null, 2));
    saved = panel(report.title, tool === 'edges' ? [actions, content, details] : [actions, details, content]);
    const address = { report: id, project: project.project };
    if (recognised) workspacePage(report.workspace, project.project, tool, address);
    else {
      currentView = 'outputs';
      markNavigation('outputs');
      history.replaceState(null, '', `?${new URLSearchParams(address)}`);
      view.replaceChildren(heading('Project outputs', project.project, { label: 'Saved outputs', action: () => navigate('outputs') }));
    }
    view.append(saved);
    if (resultAddress) history.replaceState(null, '', resultAddress);
    view.setAttribute('aria-busy', 'false');
  } catch (error) {
    if (sequence === viewSequence) {
      view.setAttribute('aria-busy', 'false');
      navigate('outputs');
      showMessage(error.message, true);
    }
  }
}

function showProjectOutputs() {
  Object.assign(paneLayout.outputs, { open: true, collapsed: false });
  renderPaneLayout('outputs');
  savePaneLayout();
  return openOutputs();
}

async function openOutputs(expandedOutput) {
  const sequence = ++outputsPaneSequence;
  outputsPaneBody.setAttribute('aria-busy', 'true');
  const title = heading('Project outputs', project.project);
  outputsPaneBody.replaceChildren(title);
  try {
    const { outputs } = await request('outputs');
    if (sequence !== outputsPaneSequence) return;

    const list = node('div', 'output-list');
    for (const output of outputs) {
      const entry = node('details', 'output-record');
      entry.open = output.id === expandedOutput;
      const summary = node('summary', '', node('strong', '', output.title));
      summary.append(node('span', 'muted', [output.workspace, output.kind, output.missing ? 'Missing' : ''].filter(Boolean).join(' · ')));
      entry.append(summary, outputMetadata(output));
      const openArtifact = () => {
        if (!canLeaveView()) return;
        if (output.package) return openPackage(output.workspace, { output: output.id, release: output.provenance.source_version });
        return openSavedReport(output.id);
      };
      if (output.database && !output.missing) {
        entry.append(button('Open database', () => openDatabase(output.database), 'primary-button'));
      }
      if (!output.missing && output.package) entry.append(
        button(`Open in ${output.workspace}`, openArtifact, 'primary-button'),
        outputDownload(output.id, `${output.workspace.toLowerCase()}.zip`));
      else if (!output.missing && output.kind === 'Parquet export') entry.append(outputDownload(output.id, 'pathways-results.parquet'));
      else if (!output.missing && output.file) entry.append(button('Open output', openArtifact));
      if (output.file && output.missing) {
        const relink = node('form', 'project-form');
        const file = workspaceField(relink, 'Locate the original file', '', 'file');
        file.required = true;
        const submit = node('button', 'quiet-button', 'Relink file');
        submit.type = 'submit';
        relink.append(submit);
        relink.addEventListener('submit', async event => {
          event.preventDefault();
          submit.disabled = true;
          try {
            await workspaceUpload('output/relink', { id: output.id }, file.files[0]);
            if (sequence !== outputsPaneSequence) return;
            showMessage('Original file relinked.');
            if (output.kind === 'Parquet export') openOutputs(output.id);
            else openArtifact();
          } catch (error) { showMessage(error.message, true); }
          finally { submit.disabled = false; }
        });
        entry.append(relink);
      }
      if (output.file) {
        const register = node('details');
        register.append(node('summary', '', 'Register a separate file'));
        const form = node('form', 'project-form');
        const file = workspaceField(form, 'External file', '', 'file');
        file.required = true;
        const submit = node('button', 'quiet-button', 'Register output');
        submit.type = 'submit';
        form.append(submit);
        form.addEventListener('submit', async event => {
          event.preventDefault();
          submit.disabled = true;
          try {
            const registered = await workspaceUpload('output/register', { id: output.id, filename: file.files[0].name }, file.files[0]);
            if (sequence !== outputsPaneSequence) return;
            showMessage('Output registered.');
            openOutputs(registered.id);
          } catch (error) { showMessage(error.message, true); }
          finally { submit.disabled = false; }
        });
        register.append(form);
        entry.append(register);
      }
      list.append(entry);
    }
    outputsPaneBody.append(panel('Saved outputs', outputs.length ? list : node('p', 'empty', 'This Project has no saved outputs.')));
    const staged = stagedSamples.get(`${project.directory}|${project.project}`) || new Map();
    const samples = new Map(sampleOutputs.map(row => [row[0], row]));
    for (const [name, row] of staged) samples.set(name, row);
    outputsPaneBody.append(panel('Sample outputs', table(['Output', 'Workspace', 'Type', 'Version'], [...samples.values()].map(
      ([name, workspace, kind, version]) => [
        button(name, () => { if (canLeaveView()) openSample(workspace, { dataset: name }); }, 'text-button'),
        workspace, kind, version,
      ]))));
  } catch (error) {
    if (sequence === outputsPaneSequence) showMessage(error.message, true);
  } finally {
    if (sequence === outputsPaneSequence) outputsPaneBody.setAttribute('aria-busy', 'false');
  }
}

const inventoryCopyType = 'application/x-activity-hub-process-selection';
const inventoryClipboardHeading = 'Activity Hub process selection';

function inventoryTransfer(activities, context) {
  const source = activities[0]?.database;
  if (!activities.length || !activities.every(item => item.database === source &&
    ['process', 'multifunctional', 'nonfunctional', 'product', 'waste', 'processwithreferenceproduct'].includes(item.type))) return null;
  return { ...projectContext(context), source, activities: activities.map(item => item.id) };
}

async function reviewInventoryTransfer(draft, title, { destination, duplicate = false } = {}) {
  const sequence = viewSequence;
  if (!canLeaveView()) return;
  try {
    if (!draft || !Array.isArray(draft.activities) || !draft.activities.length) throw new Error('Choose a process selection to copy.');
    if (draft.project !== project.project || draft.revision !== project.revision) {
      throw new Error('Copy the processes again from the active Project.');
    }
    const review = await request('activity/manage', { ...draft, operation: 'copy-selection-review' });
    if (sequence !== viewSequence || !title.isConnected) return;
    const destinations = project.databases.filter(database => !database.readOnly);
    if (!destinations.length) throw new Error('Create a writable database before copying processes.');
    if (destination && !destinations.some(database => database.name === destination)) {
      throw new Error('Choose a writable destination database.');
    }
    const form = node('form', 'project-form');
    const target = node('select');
    target.append(...destinations.map(database => new Option(database.name, database.name)));
    const preferred = destination || review.source;
    if (destinations.some(database => database.name === preferred)) target.value = preferred;
    target.disabled = duplicate;
    const copy = node('button', 'primary-button', 'Copy processes');
    copy.type = 'submit';
    form.append(settingsField('Destination database', target), copy,
      button('Cancel', () => form.closest('.activity-editor').remove()));
    const list = node('ul', 'inventory-copy-list');
    for (const [, name] of review.activities) list.append(node('li', '', name));
    revealActivityEditor(panel('Copy selected processes', [list, form]), title);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      copy.disabled = true;
      try {
        const result = await request('activity/manage', { ...draft, operation: 'copy-selection', destination: target.value });
        if (sequence !== viewSequence || !form.isConnected) return;
        showMessage(`Copied ${result.activities.length} ${result.activities.length === 1 ? 'Activity' : 'Activities'}.`);
        openActivities(result.activities);
      } catch (error) { showMessage(error.message, true); }
      finally { copy.disabled = false; }
    });
  } catch (error) { showMessage(error.message, true); }
}

function enableInventoryDrop(target, receive) {
  target.addEventListener('dragover', event => {
    if (!event.dataTransfer.types.includes(inventoryCopyType)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    target.classList.add('drop-active');
  });
  target.addEventListener('dragleave', event => {
    if (!target.contains(event.relatedTarget)) target.classList.remove('drop-active');
  });
  target.addEventListener('drop', event => {
    target.classList.remove('drop-active');
    if (!event.dataTransfer.types.includes(inventoryCopyType)) return;
    event.preventDefault();
    try { receive(JSON.parse(event.dataTransfer.getData(inventoryCopyType))); }
    catch (error) { showMessage(error.message, true); }
  });
}

function enableInventoryDestination(inventory, title, database) {
  inventory.tabIndex = 0;
  inventory.classList.add('inventory-copy-target');
  enableInventoryDrop(inventory, draft => {
    if (draft.source !== database) reviewInventoryTransfer(draft, title, { destination: database });
  });
  inventory.addEventListener('paste', event => {
    if (event.target.closest('textarea, input:not([type=checkbox]), [contenteditable=true]')) return;
    const text = event.clipboardData?.getData('text/plain') || '';
    const lineEnd = text.indexOf('\n');
    if (lineEnd < 0 || text.slice(0, lineEnd).replace(/\r$/, '') !== inventoryClipboardHeading) return;
    event.preventDefault();
    try { reviewInventoryTransfer(JSON.parse(text.slice(lineEnd + 1)), title, { destination: database }); }
    catch (error) { showMessage(error.message, true); }
  });
}

async function reviewInventoryDeletion(context, activities, target, title, refresh) {
  if (!canLeaveView()) return;
  const sequence = viewSequence;
  const selection = { ...context, activities, target };
  try {
    const review = await request('activity/manage', { ...selection, operation: 'delete-selection-review' });
    if (sequence !== viewSequence || !title.isConnected) return;
    const content = node('div', 'inventory-delete-review');
    const names = node('ul');
    for (const activity of review.activities) {
      const item = node('li', '', [activity.name, activityTypeLabel(activity.type), activity.location, activity.database].filter(Boolean).join(' · '));
      if (activity.outputs.length) {
        const outputs = node('ul');
        for (const output of activity.outputs) outputs.append(node('li', '', `${output.name} (${activityTypeLabel(output.type)})`));
        item.append(outputs);
      }
      names.append(item);
    }
    content.append(names);
    const effects = [
      [review.exchanges, 'exchange', 'exchanges', ` in ${review.consumers} other ${review.consumers === 1 ? 'Activity' : 'Activities'}`],
      [review.factors, 'characterization factor', 'characterization factors', ` in ${review.methods} impact ${review.methods === 1 ? 'category' : 'categories'}`],
      [review.setups, 'calculation setup with affected reference flows', 'calculation setups with affected reference flows', ''],
    ];
    const lines = effects.filter(([count]) => count > 0).map(([count, singular, plural, suffix]) =>
      `${count} ${count === 1 ? singular : plural}${suffix}`);
    if (lines.length) {
      const impacts = node('ul');
      for (const line of lines) impacts.append(node('li', '', line));
      content.append(node('p', 'muted', 'This also affects the following references.'), impacts);
    }
    const actions = node('div', 'project-form');
    const cancel = button('Cancel', () => {
      section.remove();
      refresh(false);
    });
    const remove = button('Delete Activities', async () => {
      remove.disabled = cancel.disabled = true;
      try {
        const result = await request('activity/manage', { ...selection, operation: 'delete-selection', confirmed: true, reviewed: review.version });
        if (context.project !== project?.project || context.revision !== project.revision) return;
        for (const id of result.ids) forgetOpenView('Activity', id);
        if (sequence === viewSequence) {
          await refresh();
          showMessage(`Deleted ${result.deleted} ${result.deleted === 1 ? 'Activity' : 'Activities'}.`);
        }
      } catch (error) {
        if (sequence === viewSequence) {
          showMessage(error.message, true);
          remove.disabled = cancel.disabled = false;
        }
      }
    }, 'quiet-button inventory-delete-confirm');
    actions.append(cancel, remove);
    content.append(node('p', 'muted', 'This deletion is permanent.'), actions);
    const section = panel(target === 'processes' ? 'Delete producing processes' : 'Delete selected Activities', content);
    revealActivityEditor(section, title);
    cancel.focus();
  } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
}

function inventorySelection(activities, selected, title, refresh) {
  const context = projectContext();
  const selection = () => [...selected.values()];
  const actions = node('div', 'row-actions');
  const count = node('span', 'muted');
  count.setAttribute('role', 'status');
  const [pageLabel, pageSelect] = settingCheckbox('Select this page', false);
  const controls = new Map();
  const copyInventory = async (ids, draft) => {
    try {
      const html = request('activity/manage', { ...context, operation: 'copy-inventory', activities: ids })
        .then(result => new Blob([result.html], { type: 'text/html' }));
      const representations = { 'text/html': html };
      if (draft) representations['text/plain'] = new Blob([inventoryClipboardHeading, '\n', JSON.stringify(draft)], { type: 'text/plain' });
      await navigator.clipboard.write([new ClipboardItem(representations)]);
      showMessage('Selected inventory copied.');
    } catch (error) { showMessage(error.message, true); }
  };
  const copyScenario = async ids => {
    try {
      await copyText(request('activity/manage', { ...context, operation: 'copy-selected-sdf', activities: ids })
        .then(result => result.text));
      showMessage('Scenario Difference File data copied.');
    } catch (error) { showMessage(error.message, true); }
  };
  const reviewDeletion = (ids, target, anchor) => reviewInventoryDeletion(context, ids, target, title, applied => {
    if (applied !== false) return refresh();
    anchor.focus();
  });
  const labels = {
    open: 'Open selected Activities', setup: 'New setup from selection', copy: 'Copy selected inventory',
    scenario: 'Copy selected for scenario file', transfer: 'Copy processes to database',
    remove: 'Delete selected Activities', processes: 'Delete producing processes',
  };
  function choices(items, anchor) {
    const ids = items.map(item => item.id);
    const references = items.filter(item => isSetupProduct(item) || item.type === 'waste');
    const draft = inventoryTransfer(items, context);
    const writable = items.length > 0 && items.every(item => project.databases.some(db => db.name === item.database && !db.readOnly));
    const hasScenarioData = items.some(item => isSetupProduct(item) || ['waste', 'process', 'multifunctional'].includes(item.type));
    const deleteProcesses = draft && items.some(item => item.type === 'product' || item.type === 'waste');
    return {
      open: [() => openActivitySelection(context, ids), !ids.length],
      setup: [() => revealActivityEditor(setupNameForm(null, 'create', null,
        { ...context, providers: references.map(item => item.id), fromSelection: true }), title), !references.length],
      copy: [() => copyInventory(ids, draft), new Set(items.map(item => item.database)).size !== 1],
      scenario: [() => copyScenario(ids), !hasScenarioData],
      transfer: [() => reviewInventoryTransfer(draft, title), !draft],
      remove: [() => reviewDeletion(ids, 'activities', anchor || buttons.remove), !writable],
      processes: deleteProcesses && [() => reviewDeletion(ids, 'processes', anchor || buttons.processes), !writable],
      duplicate: draft && writable && [() => reviewInventoryTransfer(draft, title, { destination: draft.source, duplicate: true }), false],
    };
  }
  const buttons = Object.fromEntries(Object.entries(labels).map(([id, label]) => [
    id, button(label, () => {
      const option = choices(selection())[id];
      if (option && !option[1]) option[0]();
    }),
  ]));
  buttons.remove.classList.add('danger-button');
  buttons.processes.classList.add('danger-button');
  const clear = button('Clear selection', () => { selected.clear(); sync(); });
  actions.append(...Object.values(buttons), clear);
  for (const activity of activities) {
    const control = node('input');
    control.type = 'checkbox';
    control.setAttribute('aria-label', `Select ${activity.name || activity.product || activity.id}`);
    control.addEventListener('change', () => {
      if (control.checked) selected.set(activity.id, activity);
      else selected.delete(activity.id);
      sync();
    });
    controls.set(activity.id, control);
  }
  function sync() {
    const onPage = activities.filter(item => selected.has(item.id)).length;
    for (const [id, control] of controls) control.checked = selected.has(id);
    pageSelect.disabled = !activities.length;
    pageSelect.checked = Boolean(activities.length) && onPage === activities.length;
    pageSelect.indeterminate = onPage > 0 && !pageSelect.checked;
    count.textContent = selected.size ? `${selected.size} selected` : '';
    actions.hidden = !selected.size;
    const options = choices(selection());
    for (const [id, control] of Object.entries(buttons)) {
      control.hidden = !options[id];
      control.disabled = !options[id] || options[id][1];
    }
    buttons.copy.title = buttons.copy.disabled ? 'Select Activities from one database to copy inventory.' : '';
  }
  function selectPage(checked) {
    for (const item of activities) {
      if (checked) selected.set(item.id, item);
      else selected.delete(item.id);
    }
    sync();
  }
  pageSelect.addEventListener('change', () => selectPage(pageSelect.checked));
  const toolbar = node('div', 'inventory-selection', pageLabel);
  toolbar.append(count, actions);
  sync();
  const keyboard = event => {
    if (event.key === 'Delete' && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && !buttons.remove.disabled) {
      event.preventDefault();
      buttons.remove.click();
      return;
    }
    if ((!event.ctrlKey && !event.metaKey) || event.shiftKey || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === 'a') {
      event.preventDefault();
      selectPage(true);
    } else if (key === 'c' && selected.size && !buttons.copy.disabled && !window.getSelection()?.toString()) {
      event.preventDefault();
      buttons.copy.click();
    }
  };
  const rowActions = (activity, anchor) => {
    if (!activity) return [];
    const items = selected.has(activity.id) ? selection() : [activity];
    const options = choices(items, anchor);
    const names = items.length === 1 ? {
      open: ['product', 'waste'].includes(activity.type) ? 'Open producing process' : 'Open Activity',
      setup: 'New setup from Activity', copy: 'Copy inventory',
      scenario: 'Copy for scenario file', remove: 'Delete Activity',
    } : {};
    return ['open', 'duplicate', 'transfer', 'setup', 'copy', 'scenario', 'remove', 'processes']
      .filter(id => options[id])
      .map(id => [names[id] || labels[id] || 'Duplicate here', ...options[id]]);
  };
  return { toolbar, controls, keyboard, rowActions };
}

function activitySearchSuggestions(input, search, database, context, isCurrent) {
  const list = node('ul', 'activity-suggestions');
  list.id = 'activity-search-suggestions';
  list.setAttribute('role', 'listbox');
  list.setAttribute('aria-label', 'Search suggestions');
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', list.id);
  let timer;
  let revision = 0;
  let active = -1;

  function close() {
    clearTimeout(timer);
    revision += 1;
    active = -1;
    list.hidden = true;
    list.replaceChildren();
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
  close();

  function select(value) {
    close();
    input.value = value;
    search.requestSubmit();
  }

  function update() {
    close();
    const value = input.value;
    if (value.trimStart().startsWith('=') || /["']/.test(value)) return;
    const position = input.selectionStart;
    const left = value.slice(0, position).match(/\S*$/)[0];
    const right = value.slice(position).match(/^\S*/)[0];
    const word = left + right;
    if (word.length < 2 || word.includes(':')) return;
    const before = value.slice(0, position - left.length);
    const after = value.slice(position + right.length);
    const params = new URLSearchParams({ ...context, database, word, context: before + ' ' + after });
    const requestRevision = revision;
    timer = setTimeout(async () => {
      try {
        const { completions } = await request(`activities/complete?${params}`);
        if (requestRevision !== revision || !isCurrent() || document.activeElement !== input) return;
        if (!completions.length) return;
        const options = completions.map((completion, index) => {
          const suggestion = before + completion + after;
          const option = node('li', '', suggestion);
          option.id = `${list.id}-${index}`;
          option.setAttribute('role', 'option');
          option.setAttribute('aria-selected', 'false');
          option.addEventListener('pointerdown', event => event.preventDefault());
          option.addEventListener('click', () => select(suggestion));
          return option;
        });
        list.replaceChildren(...options);
        list.hidden = false;
        input.setAttribute('aria-expanded', 'true');
      } catch (error) {
        if (requestRevision === revision && isCurrent() && error.code === 'project-changed') syncProject();
      }
    }, 250);
  }
  input.addEventListener('input', update);
  input.addEventListener('click', update);
  input.addEventListener('keyup', event => {
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') update();
  });
  input.addEventListener('blur', close);
  input.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      if (!list.hidden) event.preventDefault();
      close();
      return;
    }
    if (list.hidden) return;
    const options = [...list.children];
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      active = active === -1 && step === -1 ? options.length - 1 : (active + step + options.length) % options.length;
      options.forEach((option, index) => option.setAttribute('aria-selected', String(index === active)));
      input.setAttribute('aria-activedescendant', options[active].id);
      options[active].scrollIntoView({ block: 'nearest' });
    } else if (active !== -1 && ['Enter', 'Tab'].includes(event.key)) {
      event.preventDefault();
      select(options[active].textContent);
    }
  });
  search.addEventListener('submit', close);
  return list;
}

async function openDatabase(database, { query = '', offset = 0, kind, group, order = { column: 'name', direction: 'asc' },
  focus, selected = new Map(), tableState, target = view } = {}) {
  const inPane = target !== view;
  if (!(inPane ? canLeaveModelPane() : canLeaveView())) return;
  const sequence = nextBrowserView(target);
  const isCurrent = () => currentBrowserView(target, sequence);
  if (!inPane) {
    currentView = database ? 'databases' : 'search';
    markNavigation(currentView);
  }
  const functional = project.databases.find(item => item.name === database)?.backend === 'functional_sqlite';
  kind ??= functional ? 'products' : 'all';
  group ??= functional ? 'processor' : database ? 'none' : 'database';
  const defaultHidden = ['key', 'processor', ...(database ? ['database'] : []),
    ...(inPane ? ['product', 'location', 'unit', 'type'] : [])];
  tableState ??= { filters: new Map(), hidden: new Set(defaultHidden), collapsed: new Set() };
  target.setAttribute('aria-busy', 'true');
  try {
    const params = new URLSearchParams({ q: query, offset, kind, group, sort: order.column, direction: order.direction, details: 'true' });
    if (database) params.set('database', database);
    if (tableState.filters.size) params.set('filters', JSON.stringify(Object.fromEntries(tableState.filters)));
    const page = await request(`activities?${params}`);
    if (!isCurrent()) return;
    if (!inPane) history.replaceState(null, '', database ? `?${new URLSearchParams({ database })}` : '?search=project');
    const search = node('form', 'filter-bar');
    const label = node('label', '', 'Find Activities');
    const input = node('input');
    input.type = 'search';
    input.value = query;
    input.placeholder = 'Name, product, or location';
    label.append(input);
    const types = node('select');
    for (const [value, text] of [['all', 'All nodes'], ['products', 'Products and wastes'], ['processes', 'Processes'], ['elementary', 'Elementary flows']]) {
      types.append(new Option(text, value));
    }
    types.value = kind;
    const submit = node('button', 'quiet-button', 'Search');
    submit.type = 'submit';
    submit.prepend(node('span', 'activity-tool-icon search-icon'));
    const context = projectContext();
    const field = database ? node('div', 'activity-search', label) : label;
    if (database) field.append(activitySearchSuggestions(input, search, database, context, isCurrent));
    const title = heading(database || 'Search Project', project.project,
      database ? { label: 'All databases', action: () => inPane ? showModelPaneSection('databases') : navigate('databases') } : null);
    const selection = inventorySelection(page.activities, selected, title, () => browse({ selected: new Map() }));
    const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
    const details = page.hasCategories || group === 'categories' || tableState.filters.has('categories') ?
      [['categories', 'Categories', row => row.activity.categoryPath]] : [];
    const readOnlyDatabases = new Set(project.databases.filter(item => item.readOnly).map(item => item.name));
    const properties = new Set(page.propertyNames);
    for (const field of [group, order.column, ...tableState.filters.keys()]) {
      if (field.startsWith('property:')) properties.add(field.slice('property:'.length));
    }
    for (const name of properties) {
      details.push([`property:${name}`, name, ({ activity }) => {
        if (!Object.hasOwn(activity.properties, name)) return '';
        const { amount, unit } = activity.properties[name];
        if (!Number.isFinite(amount) || unit === null) return 'Invalid property';
        return node('span', 'inventory-property', [number.format(amount), unit].filter(Boolean).join(' '));
      }]);
    }
    const rows = page.activities.map(activity => {
      const open = button(activity.name || activity.product || String(activity.id), () => selectInventoryActivity(activity.id), 'text-button');
      const draggedRows = () => selected.has(activity.id) ? [...selected.values()] : [activity];
      const canCopy = Boolean(inventoryTransfer([activity], context));
      if (activity.providerKind || canCopy) {
        makeProviderDraggable(open, context, () => draggedRows().filter(item => item.providerKind));
      }
      if (canCopy) {
        open.addEventListener('dragstart', event => {
          const transfer = inventoryTransfer(draggedRows(), context);
          if (!transfer) return;
          event.dataTransfer.effectAllowed = 'copy';
          event.dataTransfer.setData(inventoryCopyType, JSON.stringify(transfer));
        });
      }
      const identity = node('span', 'inventory-activity-name');
      const typeIcon = activityTypeIcon(activity.type);
      if (typeIcon) identity.append(typeIcon);
      identity.append(open);
      if (readOnlyDatabases.has(activity.database)) identity.append(activityIcon('locked', 'Read-only'));
      let controls = identity;
      if (isSetupProduct(activity)) {
        const handle = button('+', () => openDroppedSetup({ ...context, providers: [activity.id] }), 'quiet-button setup-product-handle');
        handle.setAttribute('aria-label', `Create setup from ${open.textContent}`);
        handle.title = 'Create a setup or drag to Calculation setups';
        enableProviderPointerDrag(handle, context, () => [activity], '[data-setup-create-drop]');
        controls = node('div', 'inventory-product-controls', identity);
        controls.append(handle);
      }
      if (inPane && activity.providerKind) {
        const grip = node('span', 'flow-drag-grip', '⠿');
        grip.title = `Drag ${open.textContent} to a flow table`;
        grip.setAttribute('aria-hidden', 'true');
        enableFlowProviderDrag(grip, context, () => draggedRows().filter(item => item.providerKind));
        const aligned = node('div', 'inventory-product-controls', grip);
        aligned.append(controls);
        controls = aligned;
      }
      return { activity, check: selection.controls.get(activity.id), controls, identity, open };
    });
    const inventoryContents = node('div');
    const showCards = preferences.appearance.database_products_as_cards;
    const columns = [
      ['name', 'Name', row => row.controls],
      ['product', 'Product', row => row.activity.product],
      ['location', 'Location', row => row.activity.location],
      ['unit', 'Unit', row => row.activity.unit],
      ['type', 'Type', row => activityTypeLabel(row.activity.type)],
      ['database', 'Database', row => row.activity.database],
      ['processor', 'Process', row => row.activity.processorName],
      ['key', 'Activity key', row => row.activity.keyLabel], ...details,
    ];
    const grouped = group === 'none' ? '' : group;
    const options = tableColumnOptions(columns, {
      title: 'Activity table options', filterLabel: 'Filter Activity column', groupLabel: 'Group by',
      state: () => ({ ...tableState, group: grouped }), hidden: tableState.hidden,
      initialFilter: columns.some(([field]) => field === tableState.column) ? tableState.column : 'name',
      defaultHidden,
      onColumnChange: column => { tableState.column = column; },
      async change(changes) {
        options.setBusy(true);
        try {
          if (changes.group !== undefined) {
            const sameSearch = query === input.value && kind === types.value;
            return Boolean(await browse({ query: input.value, kind: types.value, group: changes.group || 'none',
              tableState: { ...tableState, collapsed: new Set() }, selected: sameSearch ? selected : new Map(), focus: 'group' }));
          }
          return Boolean(await browse({ tableState: { ...tableState, ...changes }, focus: 'filter' }));
        } finally { options.setBusy(false); }
      },
      render: draw,
    });
    options.details.classList.add('inventory-table-options');
    const filterSummary = options.details.querySelector('summary');
    filterSummary.prepend(node('span', 'activity-tool-icon filter-icon'));
    if (tableState.filters.size) {
      filterSummary.dataset.filtered = '';
      filterSummary.title = `${tableState.filters.size} active column ${tableState.filters.size === 1 ? 'filter' : 'filters'}`;
    }
    options.details.open = Boolean(tableState.open);
    options.details.addEventListener('toggle', () => { tableState.open = options.details.open; });
    const columnMenu = options.details.querySelector('.metadata-columns');
    columnMenu.hidden = showCards;
    columnMenu.querySelector('summary').prepend(node('span', 'activity-tool-icon columns-icon'));
    columnMenu.open = Boolean(tableState.columnsOpen);
    columnMenu.addEventListener('toggle', () => { tableState.columnsOpen = columnMenu.open; });
    function browse(changes = {}) {
      const state = changes.tableState || tableState;
      return openDatabase(database, { query, kind, group, order, selected, target, ...changes,
        tableState: { ...state, open: options.details.open, columnsOpen: columnMenu.open } });
    }
    const type = settingsField('Type', types);
    options.details.querySelector('form').prepend(type);
    const activeType = node('span', 'control-state', types.selectedOptions[0].text);
    search.append(field, submit, activeType);
    types.addEventListener('change', () => browse({ query: input.value, kind: types.value, selected: new Map(), focus: 'type' }));
    search.addEventListener('submit', event => {
      event.preventDefault();
      browse({ query: input.value, kind: types.value, selected: new Map() });
    });

    let sortedHeading;
    function draw() {
      sortedHeading = undefined;
      if (!rows.length) {
        inventoryContents.replaceChildren(node('p', 'empty', 'No Activities match this view.'));
        return;
      }
      if (showCards) {
        let cards = node('div', 'activity-cards');
        const listing = grouped ? node('div', 'inventory-card-groups') : cards;
        let currentGroup;
        for (const { activity, check, identity, controls } of rows) {
          if (grouped && activity.group !== currentGroup) {
            currentGroup = activity.group;
            cards = node('div', 'activity-cards');
            const section = node('details', '', node('summary', '', currentGroup || 'Unspecified'));
            const key = JSON.stringify([currentGroup]);
            section.open = !tableState.collapsed.has(key);
            section.addEventListener('toggle', () => {
              if (section.open) tableState.collapsed.delete(key);
              else tableState.collapsed.add(key);
            });
            section.append(cards);
            listing.append(section);
          }
          const card = node('article', 'activity-card', node('div', 'inventory-product-controls', check));
          card.firstChild.append(inPane ? controls : identity);
          card.append(node('p', 'muted', [activity.product, activity.location, activity.unit, activityTypeLabel(activity.type)]
            .filter(Boolean).join(' · ')));
          if (activity.categoryPath) card.append(node('p', 'muted', activity.categoryPath));
          cards.append(card);
        }
        inventoryContents.replaceChildren(listing);
        return;
      }
      const nameHidden = tableState.hidden.has('name');
      const visible = columns.filter(([field]) => field === 'name' || !tableState.hidden.has(field));
      for (const { open, activity } of rows) {
        const name = activity.name || activity.product || String(activity.id);
        open.textContent = nameHidden ? 'Open' : name;
        if (nameHidden) open.setAttribute('aria-label', `Open ${name}`);
        else open.removeAttribute('aria-label');
      }
      const grid = table(['Select', ...visible.map(([field, label]) => nameHidden && field === 'name' ? 'Actions' : label)],
        rows.map(row => [row.check, ...visible.map(([, , cell]) => cell(row))]));
      grid.classList.add('inventory-table');
      for (const [index, cell] of [...grid.querySelectorAll('thead th')].slice(1).entries()) {
        const [column, label] = visible[index];
        cell.dataset.column = column;
        if (nameHidden && column === 'name') continue;
        if (column === 'unit') {
          for (const row of grid.querySelector('tbody').rows) row.cells[index + 1].classList.add('inventory-unit');
        }
        if (column.startsWith('property:')) cell.classList.add('numeric');
        const activeSort = column === order.column;
        const ascending = order.direction === 'asc';
        const sortButton = button(label, () => {
          browse({ order: { column, direction: activeSort && ascending ? 'desc' : 'asc' }, focus: 'sort' });
        }, 'inventory-sort-heading');
        if (activeSort) {
          cell.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
          const arrow = node('span', '', ascending ? '↑' : '↓');
          arrow.setAttribute('aria-hidden', 'true');
          sortButton.append(arrow);
          sortedHeading = sortButton;
        }
        cell.replaceChildren(sortButton);
      }
      if (grouped) addTableGroups(grid, page.activities.map(activity => [activity.group]), tableState.collapsed);
      inventoryContents.replaceChildren(grid);
    }
    draw();
    const inventory = panel('Activities', [
      options.details,
      ...(rows.length || selected.size ? [selection.toolbar] : []), inventoryContents,
    ]);
    inventory.addEventListener('keydown', event => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'f') {
        event.preventDefault();
        input.focus();
      } else selection.keyboard(event);
    });
    if (page.total > 0) {
      const pagination = node('div', 'pagination',
        node('span', 'muted', `${offset + 1}–${offset + rows.length} of ${page.total.toLocaleString()}`));
      const previous = button('Previous', () => browse({ offset: Math.max(0, offset - 100) }));
      const next = button('Next', () => browse({ offset: offset + rows.length }));
      previous.disabled = offset === 0;
      next.disabled = offset + rows.length >= page.total;
      if (!previous.disabled || !next.disabled) pagination.append(previous, next);
      inventory.append(pagination);
    }
    const isWritable = name => project.databases.some(item => item.name === name && !item.readOnly);
    const writable = database && isWritable(database);
    const create = types => revealActivityEditor(activityEditor({ database, create: true }, types), title);
    if (writable) {
      enableInventoryDestination(inventory, title, database);
      title.append(button('New Activity', () => create(['process', 'emission', 'natural resource']), 'primary-button'));
    }
    const activitiesByCheckbox = new Map(rows.map(({ check, activity }) => [check, activity]));
    const popup = contextActions(inventory, 'Inventory actions');
    const panelHeading = inventory.querySelector('h2');
    panelHeading.tabIndex = -1;
    const showActions = event => {
      if (!inventoryContents.contains(event.target) && event.target !== inventory) return;
      const row = event.target.closest('tr, .activity-card');
      const activity = activitiesByCheckbox.get(row?.querySelector('input[type="checkbox"]'));
      if (row && !activity) return;
      const anchor = event.type === 'keydown' ? event.target : row?.querySelector('button.text-button') || panelHeading;
      const options = selection.rowActions(activity, anchor);
      if (activity && ['biosphere', 'emission', 'natural resource'].includes(activity.type)) {
        options.splice(1, 0, ['Edit elementary flow', () => openActivity(activity.id, undefined, { editDetails: true }),
          !isWritable(activity.database)]);
      }
      if (writable) {
        options.push(['New process', () => create(['process'])],
          ['New elementary flow', () => create(['emission', 'natural resource'])]);
      }
      if (!options.length) return;
      event.preventDefault();
      popup.show(anchor, event, options);
    };
    inventory.addEventListener('contextmenu', showActions);
    inventory.addEventListener('keydown', event => {
      if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) showActions(event);
    });
    inventory.append(popup.menu);
    target.replaceChildren(title, search, inventory);
    if (!focus) target.scrollTo(0, 0);
    if (focus === 'sort') sortedHeading?.focus({ preventScroll: true });
    if (focus === 'filter') options.details.querySelector('input[type="search"]').focus({ preventScroll: true });
    if (focus === 'group') options.groupField.querySelector('select').focus({ preventScroll: true });
    if (focus === 'type') types.focus({ preventScroll: true });
    return input;
  } catch (error) {
    if (isCurrent()) showMessage(error.message, true);
  } finally {
    if (isCurrent()) target.setAttribute('aria-busy', 'false');
  }
}

const flowAmountNumber = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6, useGrouping: false });
const flowAmountScientific = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6, notation: 'scientific' });

function formatFlowAmount(amount) {
  if (!Number.isFinite(amount)) return '';
  const magnitude = Math.abs(amount);
  const format = magnitude > 0 && (magnitude < 0.0001 || magnitude >= 1000000) ? flowAmountScientific : flowAmountNumber;
  return format.format(amount);
}

function flowAmountLabel(amount, className = '') {
  const label = node('span', className, formatFlowAmount(amount));
  if (Number.isFinite(amount)) label.title = String(amount);
  return label;
}

function flowAmount(activity, flow, onSave) {
  const form = node('form', 'flow-editor');
  form.id = `edit-flow-${flow.id}`;
  const input = node('input');
  input.type = 'number';
  input.step = 'any';
  input.required = true;
  input.value = flow.amount;
  input.title = input.value;
  input.setAttribute('aria-label', `Amount for ${flow.product} (${flow.type})`);
  const display = node('span', 'flow-amount-display', formatFlowAmount(flow.amount));
  display.setAttribute('aria-hidden', 'true');
  const save = node('button', 'primary-button', 'Save');
  save.type = 'submit';
  save.setAttribute('form', form.id);
  const cancel = button('Cancel', () => {
    input.value = flow.amount;
    input.focus({ preventScroll: true });
    updateDraft();
  });
  const controls = node('div', 'flow-draft-actions', save);
  controls.append(cancel);
  controls.hidden = true;
  const updateDraft = () => {
    const dirty = input.valueAsNumber !== flow.amount;
    controls.hidden = !dirty;
    form.toggleAttribute('data-amount-draft', dirty);
    form.closest('tr')?.toggleAttribute('data-flow-draft', dirty);
    setDraft(activity, flow.id, dirty);
  };
  input.addEventListener('input', updateDraft);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (controls.hidden || input.disabled) return;
    const focused = document.activeElement;
    const restoreFocus = focused === input || focused === save ||
      (focused === document.body && event.submitter === save);
    input.disabled = true;
    save.disabled = true;
    cancel.disabled = true;
    try {
      const updated = await request('flow', {
        ...projectContext(activity), activity: activity.id, flow: flow.id,
        amount: input.valueAsNumber, previous: flow.amount,
      });
      flow.amount = updated.amount;
      flow.direction = updated.direction;
      input.value = updated.amount;
      input.title = input.value;
      display.textContent = formatFlowAmount(updated.amount);
      updateDraft();
      showMessage('Flow amount saved.');
      onSave();
    } catch (error) {
      showMessage(error.message, true);
    } finally {
      save.disabled = false;
      cancel.disabled = false;
      input.disabled = false;
      // WebKit can keep focus on Save after its controls are hidden.
      if (restoreFocus && input.isConnected && [document.body, save].includes(document.activeElement)) {
        input.focus();
      }
    }
  });
  form.append(input, display);
  return { form, controls };
}

const activityDetailSections = [
  ['flows', 'Flows'], ['description', 'Description'], ['graph', 'Graph'],
  ['parameters', 'Parameters'], ['consumers', 'Consumers'], ['data', 'Data'],
];

function hasActivityGraph(activity) {
  return ['process', 'nonfunctional', 'multifunctional', 'processwithreferenceproduct'].includes(activity.type);
}

function rememberActivityDetails(activity, section) {
  const reopen = () => openActivity(activity.id, undefined, { section });
  rememberOpenView('Activity', activity.id, activityDisplayName(activity), reopen, 'databases');
  Object.assign(openViews.get(openViewKey('Activity', activity.id)), { activityId: activity.id, database: activity.database });
  const address = new URLSearchParams({ activity: activity.id, project: project.project });
  if (section !== 'flows') address.set('section', section);
  history.replaceState(null, '', `?${address}`);
  view.setAttribute('aria-busy', 'false');
}

function activityDetailsTabs(activity, current) {
  const tabs = node('nav', 'activity-section-nav');
  tabs.setAttribute('role', 'tablist');
  tabs.setAttribute('aria-label', 'Activity Details views');
  const select = async section => {
    if (current === section) return;
    await openActivity(activity.id, undefined, { section });
    if (visibleOpenView === openViewKey('Activity', activity.id)) {
      view.querySelector('.activity-section-nav [aria-selected="true"]')?.focus({ preventScroll: true });
    }
  };
  for (const [section, label] of activityDetailSections) {
    const tab = button(label, () => select(section), 'quiet-button');
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-selected', String(section === current));
    tab.tabIndex = section === current ? 0 : -1;
    tab.dataset.activitySection = section;
    tab.disabled = section === 'graph' && !hasActivityGraph(activity);
    tabs.append(tab);
  }
  tabs.addEventListener('keydown', async event => {
    const controls = [...tabs.querySelectorAll('button:not(:disabled)')];
    const index = controls.indexOf(event.target);
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (index < 0 || !step) return;
    event.preventDefault();
    await select(controls[(index + step + controls.length) % controls.length].dataset.activitySection);
  });
  return tabs;
}

async function openActivity(id, focusFlow, { followProcessor = false, editDetails = false, section = 'flows' } = {}) {
  if (!canLeaveView()) return;
  const sequence = ++viewSequence;
  currentView = 'databases';
  markNavigation('databases');
  view.setAttribute('aria-busy', 'true');
  try {
    let activity = await request(`activity?id=${encodeURIComponent(id)}`);
    if (sequence !== viewSequence) return;
    if (followProcessor && activity.processor?.id) {
      id = activity.processor.id;
      activity = await request(`activity?id=${encodeURIComponent(id)}`);
      if (sequence !== viewSequence) return;
    }
    if (focusFlow || editDetails) section = 'flows';
    if (section === 'graph' && hasActivityGraph(activity)) return openGraph(activity);
    if (section === 'parameters') return openParameters(++viewSequence, activity);
    if (section === 'data') return openActivityData(activity);
    if (section !== 'description' && section !== 'consumers') section = 'flows';
    rememberActivityDetails(activity, section);
    const title = heading(activityDisplayName(activity), null, { label: activity.database, action: () => openDatabase(activity.database) });
    title.classList.add('activity-heading');
    title.querySelector('.back-button').prepend(activityIcon('database'));
    const typeIcon = activityTypeIcon(activity.type, false);
    const name = title.querySelector('h1');
    if (typeIcon) name.prepend(typeIcon);
    if (activity.readOnly) {
      const lock = activityIcon('locked');
      lock.classList.add('activity-title-lock');
      name.append(lock);
    }
    const facts = node('dl', 'activity-facts');
    for (const [label, value] of [['Type', activityTypeLabel(activity.type)], ['Location', activity.location], ['Unit', activity.unit],
      ['Access', activity.readOnly ? 'Read-only' : '']]) {
      if (!value) continue;
      const fact = node('div');
      const term = node('dt', '', label);
      if (label === 'Location') term.prepend(activityIcon('location'));
      fact.append(term, node('dd', '', value));
      facts.append(fact);
    }
    title.append(facts);
    const actions = node('div', 'activity-heading-actions');
    const activityActions = [];
    const elementary = ['emission', 'natural resource', 'biosphere'].includes(activity.type);
    const showDetailsEditor = () => revealActivityEditor(activityEditor(activity,
      elementary ? [...new Set([activity.type, 'emission', 'natural resource'])] : []), title);
    if (['product', 'waste', 'processwithreferenceproduct'].includes(activity.type)) {
      activityActions.push(button('New calculation setup', () => revealActivityEditor(setupNameForm(null, 'create', activity), title)));
    }
    if (!activity.readOnly) {
      if (canAddFunctionalFlow(activity)) {
        activityActions.push(button('Add product or waste', () => openFunctionalFlowEditor(activity, title)));
      }
      activityActions.push(button('Delete', () => removeActivity(activity), 'quiet-button danger-button'));
    }
    const destinations = project.databases.filter(db => !db.readOnly &&
      (!['product', 'waste'].includes(activity.type) || db.backend === 'sqlite'));
    if (destinations.length) activityActions.push(button('Copy Activity', () => revealActivityEditor(activityCopyForm(activity, destinations), title)));
    if (activityActions.length) actions.append(actionGroup('Activity actions', activityActions));
    if (actions.childElementCount) title.append(actions);
    const tabs = activityDetailsTabs(activity, section);
    if (section === 'consumers') {
      const consumers = activity.consumerFlowCount ? consumersPanel(activity) :
        panel('Consumers', node('p', 'empty', 'No consumer exchanges.'));
      view.replaceChildren(title, tabs, consumers);
      return;
    }
    const selectedFlow = activity.flows.find(flow => flow.id === focusFlow);
    const flows = section === 'flows' && activityFlowsPanel(activity, title, elementary, selectedFlow);
    const sections = flows ? [flows] :
      [panel('Description', node('p', 'activity-description', activity.description || 'No description.'),
        !activity.readOnly ? button('Edit details', showDetailsEditor, 'primary-button') : undefined)];
    if (activity.referenceProduct || activity.categories.length || activity.classifications.length) {
      const details = node('dl', 'output-metadata activity-metadata');
      for (const [label, value] of [['Reference product', activity.referenceProduct],
        ['Categories', activity.categories.join(' › ')], ...activity.classifications]) {
        if (value) details.append(node('dt', '', label), node('dd', '', value));
      }
      if (details.childElementCount) sections.push(panel('Metadata', details));
    }
    if (flows && activity.processor) sections.push(panel('Producing process', node('div', 'activity-description', button(activity.processor.name,
      () => openActivity(activity.processor.id), 'text-button'))));
    if (flows && activity.products.length) sections.push(panel('Products and wastes', table(['Product or waste', 'Type', 'Database'],
      activity.products.map(item => [button(activityDisplayName(item), () => openActivity(item.id), 'text-button'), item.type, item.database]))));
    if (flows && activity.allocation) sections.push(allocationPanel(activity));
    view.replaceChildren(title, tabs, ...sections);
    if (selectedFlow) {
      const row = flows.querySelector(`[data-flow-id="${CSS.escape(String(selectedFlow.id))}"]`);
      row.querySelector('input[type="checkbox"]').focus({ preventScroll: true });
      row.scrollIntoView({ block: 'center', inline: 'nearest' });
    } else if (editDetails && !activity.readOnly) showDetailsEditor();
  } catch (error) {
    if (sequence === viewSequence) showMessage(error.message, true);
  } finally {
    if (sequence === viewSequence) view.setAttribute('aria-busy', 'false');
  }
}

async function openActivityData(activity) {
  if (!canLeaveView()) return;
  const sequence = ++viewSequence;
  const title = heading('Activity Data', activityDisplayName(activity), { label: 'Activity Details', action: () => openActivity(activity.id) });
  const columns = [['field', 'Field'], ['value', 'Value'], ['activity', 'Activity'], ['database', 'Database'], ['id', 'Node ID']];
  const hidden = new Set(['database', 'id']);
  const collapsed = new Set();
  const content = node('div');
  const context = projectContext(activity);
  let nodes = [];
  let state = { group: 'activity', filters: new Map() };
  let latestRequest = 0;
  const options = tableColumnOptions(columns, {
    title: 'Activity Data table options', filterLabel: 'Filter data column', groupLabel: 'Group data by',
    initialFilter: 'field', state: () => state, hidden, defaultHidden: ['database', 'id'], render,
    change: changes => load({ ...state, ...changes }),
  });
  rememberActivityDetails(activity, 'data');
  view.replaceChildren(title, activityDetailsTabs(activity, 'data'), panel('Stored fields', [options.details, content]));

  async function load(next = state, focus) {
    const id = ++latestRequest;
    content.setAttribute('aria-busy', 'true');
    options.setBusy(true);
    try {
      const params = new URLSearchParams({ ...context, id: activity.id, filters: JSON.stringify(Object.fromEntries(next.filters)) });
      const result = await request(`activity/data?${params}`);
      if (sequence !== viewSequence || id !== latestRequest) return false;
      nodes = result.nodes;
      if (state.group !== next.group) collapsed.clear();
      state = next;
      options.refresh();
      render(focus);
      return true;
    } catch (error) {
      if (sequence === viewSequence && id === latestRequest) showMessage(error.message, true);
      return false;
    } finally {
      if (id === latestRequest) {
        content.removeAttribute('aria-busy');
        options.setBusy(false);
      }
    }
  }

  function render(focus) {
    const visible = columns.filter(([field]) => !hidden.has(field));
    let entries = nodes.flatMap(item => item.fields.map(field => ({
      item, field, values: { field: field.name, value: field.value, activity: item.label, database: item.database, id: item.id },
    })));
    const group = state.group;
    const groupName = entry => group === 'activity' ? entry.item.label + ' (' + entry.item.id + ')' : entry.values[group];
    if (group && group !== 'activity') {
      const grouped = new Map();
      for (const entry of entries) {
        const key = groupName(entry);
        if (!grouped.has(key)) grouped.set(key, []);
        grouped.get(key).push(entry);
      }
      entries = [...grouped.keys()].sort((a, b) => a.localeCompare(b)).flatMap(key => grouped.get(key));
    }
    let focusTarget;
    const rows = entries.map(({ item, field, values }) => {
      const cells = visible.map(([key]) => key === 'value' ? node('code', 'activity-data-value', values.value) : values[key]);
      if (!field.editable) return [...cells, 'Read-only'];
      const identity = { id: item.id, field: field.name };
      const edit = button('Edit', () => {
        const editor = activityDataEditor(activity, item, field, () => {
          if (sequence === viewSequence) return load(state, identity);
        });
        revealActivityEditor(editor, title);
        editor.querySelector('textarea').focus();
      });
      if (focus?.id === item.id && focus.field === field.name) focusTarget = edit;
      return [...cells, edit];
    });
    const grid = table([...visible.map(([, label]) => label), 'Actions'], rows);
    grid.classList.add('activity-data-table');
    grid.querySelector('table').setAttribute('aria-label', 'Activity data fields');
    if (group) addTableGroups(grid, entries.map(entry => [groupName(entry)]), collapsed);
    content.replaceChildren(grid);
    if (!rows.length) content.append(node('p', 'empty', 'No Activity data fields match.'));
    if (focus) (focusTarget || options.details.querySelector('summary')).focus({ preventScroll: true });
  }

  await load();
}

function activityDataEditor(activity, item, field, onSave) {
  const form = node('form', 'project-form');
  const value = node('textarea');
  value.value = field.value;
  value.rows = 4;
  value.required = true;
  const save = node('button', 'primary-button', 'Save value');
  save.type = 'submit';
  form.append(settingsField(`Value for ${field.name}`, value), save,
    button('Cancel', () => form.closest('.activity-editor').remove()));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    save.disabled = true;
    try {
      await request('activity/manage', { ...projectContext(activity), operation: 'edit-data', id: item.id,
        field: field.name, previous: field.value, value: value.value });
      if (form.isConnected) {
        form.closest('.activity-editor').remove();
        showMessage('Activity data saved.');
      }
      await onSave();
    } catch (error) { showMessage(error.message, true); }
    finally { save.disabled = false; }
  });
  return panel(`Edit ${field.name}`, form);
}

async function openGraph(activity) {
  if (!canLeaveView()) return;
  const sequence = ++viewSequence;
  const context = projectContext(activity);
  const title = heading('Graph Explorer', activity.name, { label: 'Activity Details', action: () => openActivity(activity.id) });
  const camera = { plot: 'explorer', viewports: new Map() };
  const providerPicker = {};
  const content = node('div', 'graph-layout');
  rememberActivityDetails(activity, 'graph');
  view.replaceChildren(title, activityDetailsTabs(activity, 'graph'), panel('Process network', content));
  let graph;
  let selected = activity.id;
  let busy = false;
  let inspectorOptions;
  const call = async (operation, fields = {}) => {
    if (busy) return;
    busy = true;
    content.setAttribute('aria-busy', 'true');
    try {
      graph = await request('graph', { ...context, operation, activity: activity.id, id: graph?.id, ...fields });
      if (sequence !== viewSequence) return;
      if (operation === 'reset') {
        selected = graph.center_id;
        camera.viewports.clear();
      }
      if (!graph.nodes.some(node => node.process_id === selected)) selected = graph.center_id;
      render();
      if (operation === 'drop-providers') showMessage(`Added ${graph.created} ${graph.created === 1 ? 'flow' : 'flows'} to ${activity.name}.`);
    } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
    finally {
      busy = false;
      content.setAttribute('aria-busy', 'false');
    }
  };
  const revealCounterparts = (pending, all = false) => pending.flow
    ? call('expand-flow', { host: pending.host_process_id, flow: pending.flow, all })
    : call('expand-listed', { host: pending.host_process_id, side: pending.side });
  const removeProcess = id => {
    if (id !== graph.center_id) call('remove', { host: id });
  };
  content.addEventListener('keydown', event => {
    if (event.key !== 'Delete' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (!event.target.closest('.graph-scroll, .graph-inspector') || selected === graph.center_id) return;
    event.preventDefault();
    removeProcess(selected);
  });
  const render = () => {
    const focused = document.activeElement?.closest('.graph-scroll, .graph-inspector');
    const restoreFocus = content.contains(focused);
    const focusKey = restoreFocus && document.activeElement.getAttribute('data-graph-focus');
    const optionsFocused = inspectorOptions?.contains(document.activeElement);
    const optionsOpen = inspectorOptions?.open;
    const active = graph.nodes.find(node => node.process_id === selected);
    const chart = networkDiagram(graph, selected, id => {
      selected = id;
      render();
    }, undefined, {
      reveal: revealCounterparts,
      changeSide: (operation, host, side) => call(operation, { host, side }),
      removeProcess,
      openProcess: openActivity,
    });
    const inspector = node('div', 'graph-inspector', node('h3', '', active.name || active.product));
    inspector.append(node('p', 'muted', [active.product, active.database, active.location, active.readOnly ? 'Read-only' : ''].filter(Boolean).join(' · ')));
    const actions = node('div', 'graph-controls');
    actions.append(button('Open Activity Details', () => openActivity(selected), 'primary-button'));
    const graphOptions = node('div', 'row-actions');
    for (const [side, label] of [['upstream', 'suppliers'], ['downstream', 'consumers']]) {
      const expand = button(`Expand ${label}`, () => call('expand', { host: selected, side }));
      const collapse = button(`Collapse ${label}`, () => call('collapse', { host: selected, side }));
      expand.disabled = !active[`expand_${side}`];
      collapse.disabled = !active[`collapse_${side}`];
      graphOptions.append(expand, collapse);
    }
    if (selected !== graph.center_id) graphOptions.append(button('Remove from graph', () => removeProcess(selected)));
    graphOptions.append(button('Reset graph', () => call('reset')));
    if (!active.readOnly) actions.append(button('Add flow', () => {
      const host = active.process_id;
      revealActivityEditor(panel('Add flow', flowProviderForm({ ...context, id: host }, undefined, async fields => {
        await request('flow/manage', { ...context, activity: host, ...fields });
        if (sequence !== viewSequence) return;
        view.querySelector('.activity-editor')?.remove();
        await call('refresh', { host });
      })), title);
    }));
    const [toggleField, toggle] = settingCheckbox('Show all connections among visible processes', !graph.directOnly);
    toggle.addEventListener('change', () => call('all-links', { enabled: toggle.checked }));
    inspectorOptions = optionDisclosure('Graph options', graphOptions, toggleField);
    inspectorOptions.open = Boolean(optionsOpen);
    describeOptions(inspectorOptions, graph.directOnly ? '' : 'All connections');
    actions.append(inspectorOptions);
    inspector.append(actions);
    const incident = graph.edges.filter(edge => edge.host_process_id === selected || edge.source_id === `p:${selected}` || edge.target_id === `p:${selected}`);
    const nodes = new Map(graph.nodes.map(node => [node.id, node]));
    const amount = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 5 });
    if (incident.length) inspector.append(table(['Connection', 'Product or waste', 'Amount', 'Action'], incident.map(edge => {
      const source = nodes.get(edge.source_id);
      const target = nodes.get(edge.target_id);
      const pending = [source, target].find(item => item?.kind === 'remainder') || edge;
      const direction = pending.side === 'upstream' ? 'supplier' : 'consumer';
      const action = node('div', 'graph-controls');
      if (pending.expandable) {
        const label = pending.hidden_count === 1 ? 'Show counterpart' : 'Show next counterparts';
        action.append(button(label, () => revealCounterparts(pending)));
        if (pending.can_expand_all && pending.hidden_count > 1) {
          action.append(button('Show remaining', () => revealCounterparts(pending, true)));
        }
      }
      let description = source?.name && target?.name ? `${source.name} → ${target.name}` : direction;
      if (pending.expandable) description = `${pending.hidden_count} hidden ${direction}${pending.hidden_count === 1 ? '' : 's'}`;
      return [[description, edge.role === 'substitution' ? 'Substitution' : '', edge.functional_at ? 'Functional flow' : ''].filter(Boolean).join(' · '),
        edge.product || 'Additional processes', edge.amount == null ? '—' : `${amount.format(edge.amount)} ${edge.unit || ''}`, action];
    })));
    const canvas = graphViewport(chart, camera);
    const center = graph.nodes.find(node => node.process_id === graph.center_id);
    if (center.readOnly) content.replaceChildren(canvas, inspector);
    else {
      const guidance = node('div', 'flow-direction-heading', node('span', 'muted', `Drop providers here to add flows to ${activity.name}.`));
      guidance.append(node('span', 'flow-drop-action'));
      const target = node('div', 'graph-drop-target', guidance);
      target.append(canvas);
      enableProviderDrop(target, context, 'graph', providers => {
        if (canLeaveView()) call('drop-providers', { providers });
      });
      content.replaceChildren(flowProviderSources(context, providerPicker), target, inspector);
    }
    if (optionsFocused) inspectorOptions.querySelector('summary').focus({ preventScroll: true });
    else if (restoreFocus) {
      const sameControl = focusKey && chart.querySelector(`[data-graph-focus="${CSS.escape(focusKey)}"]`);
      (sameControl || chart.querySelector('.network-card.selected') || canvas.querySelector('.graph-scroll')).focus({ preventScroll: true });
    }
  };
  await call('open');
}

function networkDiagram(graph, selected, select, presentation, explorer, sankey) {
  const groups = new Map();
  const rankByNode = new Map(graph.nodes.map(item => [item.id, item.rank ?? 0]));
  for (const item of graph.nodes) {
    const rank = item.kind === 'remainder' ? (rankByNode.get(`p:${item.host_process_id}`) ?? 0) + (item.side === 'upstream' ? -1 : 1)
      : rankByNode.get(item.id);
    if (!groups.has(rank)) groups.set(rank, []);
    groups.get(rank).push(item);
  }
  const ranks = [...groups.keys()].sort((a, b) => presentation ? b - a : a - b);
  const vertical = presentation?.direction === 'vertical';
  const widestRank = Math.max(0, ...[...groups.values()].map(items => items.length));
  const cardWidth = 178;
  const cardHeight = 61;
  const dense = presentation && graph.edges.length > graph.nodes.length * 2;
  const horizontalStep = presentation ? (dense ? 428 : 356) : 248;
  const verticalStep = dense ? 207 : 166;
  const width = Math.max(540, (vertical ? widestRank * 248 : ranks.length * horizontalStep) + 96);
  const height = Math.max(280, (vertical ? ranks.length * verticalStep : widestRank * 84) + 44);
  const chart = svgNode('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'group', 'aria-label': 'Suppliers, processes and consumers' });
  const markers = svgNode('defs', {});
  const markerColors = { exchange: 'var(--muted)', waste: 'var(--negative-bar)', substitution: 'var(--positive-bar)',
    impact: 'var(--traversal-path-impact)', benefit: 'var(--traversal-path-benefit)', neutral: 'var(--muted)' };
  for (const [type, color] of Object.entries(markerColors)) {
    const impact = ['impact', 'benefit', 'neutral'].includes(type);
    const marker = svgNode('marker', { id: `network-${type}`, markerWidth: impact ? 12 : 8, markerHeight: impact ? 12 : 8,
      refX: 7, refY: 4, orient: 'auto', viewBox: '0 0 8 8', ...(impact ? { markerUnits: 'userSpaceOnUse' } : {}) });
    marker.append(svgNode('path', { d: 'M0,0 L8,4 L0,8 z', fill: color }));
    markers.append(marker);
  }
  chart.append(markers);
  const positions = new Map();
  const connections = new Set(graph.edges.map(edge => `${edge.source_id}:${edge.target_id}`));
  ranks.forEach((rank, level) => groups.get(rank).forEach((item, index, items) => {
    positions.set(item.id, vertical
      ? { x: (width - ((items.length - 1) * 248 + cardWidth)) / 2 + index * 248, y: 36 + level * verticalStep }
      : { x: 48 + level * horizontalStep, y: (height - items.length * 84) / 2 + index * 84 });
  }));
  const labels = svgNode('g', { class: 'network-labels' });
  const flowLabels = [];
  const branchActions = new Map(sankey ? graph.nodes.map(item => [item.id, sankey.branch(item)]) : []);
  const plotNodes = new Map(graph.nodes.map(item => [item.id, item]));
  const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 4 });
  const labelText = (kind, value) => svgNode('tspan', { class: `edge-label-${kind}` }, value);
  for (const edge of graph.edges) {
    const host = positions.get(`p:${edge.host_process_id}`);
    const source = positions.get(edge.source_id) || (edge.kind === 'stub' && host && { x: host.x + (edge.side === 'upstream' ? -46 : 46), y: host.y });
    const target = positions.get(edge.target_id) || (edge.kind === 'stub' && host && { x: host.x + (edge.side === 'upstream' ? -44 : 44), y: host.y });
    if (!source || !target) continue;
    const alongY = Boolean(presentation) && (vertical ? source.y !== target.y : source.x === target.x);
    const direction = alongY ? target.y >= source.y : target.x >= source.x;
    const impact = edge.path_sign == null ? '' : traversalImpact(edge.path_sign);
    const type = impact || (['waste', 'substitution'].includes(edge.role) ? edge.role : 'exchange');
    const reciprocal = edge.source_id !== edge.target_id && connections.has(`${edge.target_id}:${edge.source_id}`);
    const crossSize = alongY ? cardWidth : cardHeight;
    const port = Math.round(crossSize * (reciprocal ? (direction ? 0.2 : 0.8) : 0.48));
    const stub = edge.kind === 'stub' && host;
    const start = stub ? host.x + (edge.side === 'upstream' ? -36 : cardWidth)
      : (alongY ? source.y + (direction ? cardHeight : 0) : source.x + (direction ? cardWidth : 0));
    const end = stub ? start + 36
      : (alongY ? target.y + (direction ? 0 : cardHeight) : target.x + (direction ? 0 : cardWidth));
    const sourceCross = (alongY ? source.x : source.y) + port;
    const targetCross = (alongY ? target.x : target.y) + port;
    const midpoint = (start + end) / 2;
    const point = (axis, cross) => alongY ? `${cross},${axis}` : `${axis},${cross}`;
    const curve = `M${point(start, sourceCross)} C${point(midpoint, sourceCross)} ${point(midpoint, targetCross)} ${point(end, targetCross)}`;
    const path = svgNode('path', { d: curve,
      class: `network-edge ${type}${edge.functional_at ? ' functional' : ''}`, 'marker-end': `url(#network-${type})`,
      'stroke-width': edge.weight || (edge.functional_at ? 2.5 : 1.5),
      ...(impact ? { 'data-path-impact': impact, stroke: markerColors[impact] } : {}) });
    path.append(svgNode('title', {}, edge.tooltip || [edge.product, edge.amount, edge.amount_unit || edge.unit, edge.role].filter(value => value != null).join(' ')));
    const expandable = explorer && (edge.expandable || (edge.center_functional && edge.host_process_id));
    if (expandable) {
      const label = `Show ${edge.side === 'upstream' ? 'suppliers' : 'consumers'} for ${edge.product}`;
      const control = svgNode('g', { class: 'network-flow-action', role: 'button', tabindex: 0, 'aria-label': label,
        'data-graph-focus': JSON.stringify([edge.host_process_id, edge.flow]) });
      control.append(path, svgNode('path', { class: 'network-flow-hit', d: curve, 'aria-hidden': 'true' }));
      activateGraphControl(control, () => explorer.reveal(edge));
      chart.append(control);
    } else chart.append(path);
    if (explorer && edge.functional_at && edge.kind !== 'remainder') {
      const [x, y] = edge.functional_at === 'source' ? [start, sourceCross] : [end, targetCross];
      const offset = (direction ? 1 : -1) * (edge.functional_at === 'source' ? 4 : -4);
      chart.append(svgNode('circle', { class: 'network-functional-end', cx: x + offset, cy: y, r: 3.5, 'aria-hidden': 'true' }));
    }
    if (!presentation) continue;
    const lines = [];
    if (presentation.flows && edge.product) {
      const product = edge.product.length > 28 ? `${edge.product.slice(0, 27)}…` : edge.product;
      lines.push(labelText('flow', product));
    }
    const impacts = [];
    if (presentation.absolute && edge.impact_cumulative != null) {
      const unit = edge.impact_unit || '';
      impacts.push(labelText('absolute', [number.format(edge.impact_cumulative), unit.length > 22 ? `${unit.slice(0, 21)}…` : unit]
        .filter(Boolean).join(' ')));
    }
    if (presentation.relative && edge.impact_pct_total != null) {
      impacts.push(labelText('relative', `${number.format(edge.impact_pct_total)}%`));
    }
    if (!lines.length && !impacts.length) continue;
    if (impacts.length) {
      const impactLine = svgNode('tspan', {});
      impactLine.append(impacts[0]);
      if (impacts.length > 1) impactLine.append(document.createTextNode(' · '), impacts[1]);
      lines.push(impactLine);
    }
    const anchor = t => {
      const axis = start + (end - start) * (1.5 * t * (1 - t) + t ** 3);
      const cross = sourceCross + (targetCross - sourceCross) * t ** 2 * (3 - 2 * t);
      return alongY ? [cross, axis] : [axis, cross];
    };
    const nodeName = id => plotNodes.get(id)?.name || plotNodes.get(id)?.product || 'Process';
    flowLabels.push({ lines, anchor, alongY, description: `${nodeName(edge.source_id)} → ${nodeName(edge.target_id)}` });
  }
  if (flowLabels.length) {
    const occupied = [...positions].map(([id, { x, y }]) => ({ x: x - 5, y: y - 5,
      width: cardWidth + 10 + (!vertical && branchActions.get(id) ? 28 : 0),
      height: cardHeight + 10 + (vertical && branchActions.get(id) ? 28 : 0) }));
    const chartHeight = placeNetworkLabels(labels, flowLabels, occupied, width, height);
    chart.setAttribute('viewBox', `0 0 ${width} ${chartHeight}`);
    chart.setAttribute('height', chartHeight);
    chart.append(labels);
  }
  for (const item of graph.nodes) {
    const { x, y } = positions.get(item.id);
    const process = item.kind === 'process';
    const remainder = item.kind === 'remainder' && item.expandable && explorer;
    const counterpart = item.side === 'upstream' ? 'supplier' : 'consumer';
    const title = remainder ? `${item.hidden_count} more ${counterpart}${item.hidden_count === 1 ? '' : 's'}`
      : item.name || item.product || 'Additional processes';
    const activate = process ? event => {
      if (explorer && event.type === 'click' && event.altKey) explorer.removeProcess(item.process_id);
      else select(item.process_id);
    } : remainder && (() => explorer.reveal(item));
    const card = svgNode('g', { transform: `translate(${x},${y})`, class: `network-card${remainder ? ' remainder' : ''}${item.is_center ? ' center' : ''}${item.process_id === selected ? ' selected' : ''}`,
      ...(activate ? { role: 'button', tabindex: 0, 'aria-label': remainder ? `Show ${title}` : title } : {}),
      ...(process && explorer ? { 'data-graph-focus': `process:${item.process_id}` } : {}),
      ...(process && sankey ? { 'data-sankey-focus': `process:${item.id}`, 'aria-haspopup': 'dialog' } : {}),
      ...(process ? { 'aria-pressed': String(item.process_id === selected) } : {}) });
    const trim = value => (value || '').length > 24 ? `${value.slice(0, 23)}…` : value || '';
    const fill = item.fill || (item.color_key && traversalColor(item.color_key));
    const impact = item.direct_emissions_score == null ? {} : { 'data-direct-impact': traversalImpact(item.direct_emissions_score) };
    card.append(svgNode('rect', { width: cardWidth, height: cardHeight, rx: 9, ...impact,
      ...(fill ? { class: 'colored', fill } : {}) }), svgNode('title', {}, item.tooltip || title),
      svgNode('text', { x: 11, y: 24 }, trim(title)), svgNode('text', { x: 11, y: 43, class: 'secondary' }, trim(item.product || item.location)));
    if (activate) activateGraphControl(card, activate, Boolean(explorer || sankey));
    if (process && explorer) {
      card.addEventListener('contextmenu', event => {
        event.preventDefault();
        explorer.openProcess(item.process_id);
      });
    }
    chart.append(card);
    if (process && explorer) appendGraphBranchControls(chart, item, x, y, cardWidth, explorer.changeSide);
    if (process && sankey) {
      const open = event => {
        event.preventDefault();
        sankey.openProcess(item, card, event);
      };
      card.addEventListener('contextmenu', open);
      card.addEventListener('keydown', event => {
        if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) open(event);
      });
      const branch = branchActions.get(item.id);
      if (branch) {
        appendSankeyBranchControl(chart, item, branch, vertical, x, y, cardWidth, cardHeight);
      }
    }
  }
  return chart;
}

function placeNetworkLabels(layer, flowLabels, occupied, width, height) {
  const measure = document.createElement('canvas').getContext('2d');
  measure.font = '600 10px system-ui';
  const shorten = (text, maximum) => {
    if (measure.measureText(text).width <= maximum) return text;
    const letters = Array.from(text.slice(0, 65));
    while (measure.measureText(`${letters.join('')}…`).width > maximum) letters.pop();
    return `${letters.join('')}…`;
  };
  const leaders = svgNode('g', { stroke: 'var(--muted)', 'stroke-opacity': 0.6, 'pointer-events': 'none', 'aria-hidden': 'true' });
  layer.append(leaders);
  const lineHeight = 13;
  const cellSize = 64;
  const cells = new Map();
  const cellKeys = function* ({ x, y, width, height }) {
    for (let col = Math.floor(x / cellSize); col <= Math.floor((x + width) / cellSize); col++) {
      for (let row = Math.floor(y / cellSize); row <= Math.floor((y + height) / cellSize); row++) yield `${col}:${row}`;
    }
  };
  const reserve = box => {
    for (const key of cellKeys(box)) {
      if (!cells.has(key)) cells.set(key, []);
      cells.get(key).push(box);
    }
  };
  occupied.forEach(reserve);
  const overlaps = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
  const isFree = box => {
    if (box.x < 4 || box.y < 4 || box.x + box.width > width - 4 || box.y + box.height > height - 4) return false;
    for (const key of cellKeys(box)) {
      if (cells.get(key)?.some(neighbor => overlaps(box, neighbor))) return false;
    }
    return true;
  };
  const size = lines => ({ width: Math.ceil(Math.max(...lines.map(line => measure.measureText(line.textContent).width))) + 8,
    height: lines.length * lineHeight + 4 });
  const draw = (lines, box, description) => {
    const x = box.x + box.width / 2;
    const label = svgNode('text', { class: 'network-flow-label', x, y: box.y + 12, 'text-anchor': 'middle', fill: 'var(--ink)',
      stroke: 'var(--surface)', 'stroke-width': 3, 'stroke-linejoin': 'round', 'paint-order': 'stroke',
      'font-family': 'system-ui', 'font-size': 10, 'font-weight': 600, 'pointer-events': 'none', 'aria-hidden': 'true' });
    for (const [index, line] of lines.entries()) {
      line.setAttribute('x', x);
      line.setAttribute('dy', index === 0 ? 0 : lineHeight);
      label.append(line);
    }
    label.append(svgNode('title', {}, description));
    layer.append(label);
  };
  const outside = [];
  for (const flow of flowLabels) {
    const bounds = size(flow.lines);
    let chosen;
    for (const offset of [0, -18, 18, -36, 36, -54, 54]) {
      for (const position of [0.45, 0.3, 0.62, 0.78, 0.2]) {
        const [ax, ay] = flow.anchor(position);
        const x = ax + (flow.alongY ? offset : 0);
        const y = ay + (flow.alongY ? 0 : offset) - 11;
        const box = { x: x - bounds.width / 2, y: y - bounds.height / 2, ...bounds };
        if (isFree(box)) {
          chosen = { box, ax, ay, offset };
          break;
        }
      }
      if (chosen) break;
    }
    if (!chosen) {
      outside.push(flow);
      continue;
    }
    const { box, ax, ay, offset } = chosen;
    reserve(box);
    if (offset) {
      const x2 = Math.max(box.x, Math.min(ax, box.x + box.width));
      const y2 = Math.max(box.y, Math.min(ay, box.y + box.height));
      leaders.append(svgNode('line', { x1: ax, y1: ay, x2, y2 }));
    }
    draw(flow.lines, box, flow.description);
  }
  if (!outside.length) return height;

  layer.append(svgNode('line', { x1: 24, x2: width - 24, y1: height, y2: height, stroke: 'var(--edge)' }),
    svgNode('text', { x: 24, y: height + 23, fill: 'var(--ink)', 'font-family': 'system-ui', 'font-size': 12, 'font-weight': 600 }, 'Flow labels'));
  let x = 24;
  let y = height + 33;
  let rowHeight = 0;
  for (const flow of outside) {
    const caption = shorten(flow.description, Math.min(280, width - 56));
    const lines = [svgNode('tspan', {}, caption), ...flow.lines];
    const bounds = size(lines);
    if (x > 24 && x + bounds.width > width - 24) {
      x = 24;
      y += rowHeight + 6;
      rowHeight = 0;
    }
    draw(lines, { x, y, ...bounds }, flow.description);
    x += bounds.width + 14;
    rowHeight = Math.max(rowHeight, bounds.height);
  }
  return y + rowHeight + 18;
}

function activateGraphControl(control, action, focusOnClick = true) {
  control.addEventListener('click', event => {
    if (focusOnClick) control.focus({ preventScroll: true });
    action(event);
  });
  control.addEventListener('keydown', event => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    action(event);
  });
}

function appendGraphBranchControls(chart, item, x, y, width, changeSide) {
  for (const [side, label] of [['upstream', 'suppliers'], ['downstream', 'consumers']]) {
    const left = side === 'upstream';
    let top = y + 5;
    for (const action of ['expand', 'collapse']) {
      if (!item[`${action}_${side}`]) continue;
      const name = `${action === 'expand' ? 'Expand' : 'Collapse'} ${label} for ${item.name || item.product}`;
      const control = svgNode('g', { class: 'network-branch-control', transform: `translate(${left ? x - 25 : x + width + 3},${top})`,
        role: 'button', tabindex: 0, 'aria-label': name, 'data-graph-focus': `${action}:${side}:${item.process_id}` });
      const points = left === (action === 'expand') ? '7,11 15,6 15,16' : '15,11 7,6 7,16';
      control.append(svgNode('rect', { width: 22, height: 22, rx: 5 }), svgNode('polygon', { points }), svgNode('title', {}, name));
      activateGraphControl(control, () => changeSide(action, item.process_id, side));
      chart.append(control);
      top += 25;
    }
  }
}

function appendSankeyBranchControl(chart, item, branch, vertical, x, y, width, height) {
  const label = `${branch.expand ? 'Expand' : 'Collapse'} suppliers for ${item.name || item.product}`;
  const position = vertical ? [x + (width - 24) / 2, y + height + 4] : [x + width + 4, y + (height - 24) / 2];
  const control = svgNode('g', { class: 'network-branch-control', role: 'button', tabindex: 0, 'aria-label': label,
    'aria-disabled': String(branch.disabled), 'data-sankey-focus': `branch:${item.id}`, transform: `translate(${position.join(',')})` });
  const direction = (branch.expand ? 0 : 180) + (vertical ? 0 : -90);
  control.append(svgNode('rect', { width: 24, height: 24, rx: 5 }),
    svgNode('polygon', { points: '7,9 17,9 12,16', transform: `rotate(${direction},12,12)` }), svgNode('title', {}, label));
  if (!branch.disabled) activateGraphControl(control, branch.activate);
  chart.append(control);
}

function flowContext(activity, flow) {
  return { ...projectContext(activity), activity: activity.id, flow: flow?.id };
}

const providerDragType = 'application/x-activity-hub-providers';
const setupProductsDragType = 'application/x-activity-hub-setup-products';
const providerDragInputOnly = `${providerDragType}-input-only`;
const providerDragOutputOnly = `${providerDragType}-output-only`;
const providerDragKindPrefix = `${providerDragType}-kind-`;
const categoryDragType = 'application/x-activity-hub-categories';

function isSetupProduct(item) {
  return item.type === 'product' || item.type === 'processwithreferenceproduct';
}

function makeCategoryDraggable(control, context, categories) {
  control.draggable = true;
  control.addEventListener('dragstart', event => {
    event.dataTransfer.effectAllowed = 'copy';
    event.dataTransfer.setData(categoryDragType, JSON.stringify({
      ...projectContext(context), categories: categories().map(item => item.name),
    }));
  });
  return control;
}

function dragChoiceRows(items, labelFor, makeDraggable) {
  const selected = new Set();
  return items.map((item, index) => {
    const label = labelFor(item, index);
    const control = node('input');
    control.type = 'checkbox';
    control.setAttribute('aria-label', `Select ${label}`);
    control.addEventListener('change', () => {
      if (control.checked) selected.add(item);
      else selected.delete(item);
    });
    const source = makeDraggable(node('span', 'flow-provider-drag', label),
      () => selected.has(item) ? items.filter(candidate => selected.has(candidate)) : [item]);
    const row = node('div', 'flow-provider-source', control);
    row.append(source);
    return row;
  });
}

function makeProviderDraggable(control, context, providers) {
  control.draggable = true;
  control.addEventListener('dragstart', event => {
    const items = providers();
    if (!items.length) return;
    event.dataTransfer.effectAllowed = 'copy';
    const payload = JSON.stringify({
      ...projectContext(context), providers: [...new Set(items.map(item => item.id))],
    });
    event.dataTransfer.setData(providerDragType, payload);
    if (items.every(item => isSetupProduct(item) && providerKind(item) === 'product')) {
      event.dataTransfer.setData(setupProductsDragType, payload);
    }
    // Only MIME types are visible to the destination before the drop.
    const kind = providerDropKind(items);
    for (const restriction of providerDragRestrictions(kind)) event.dataTransfer.setData(restriction, '');
    if (kind) event.dataTransfer.setData(providerDragKindPrefix + kind, '');
  });
  return control;
}

function providerDragRestrictions(kind) {
  if (kind === 'resource') return [providerDragInputOnly];
  if (kind === 'emission') return [providerDragOutputOnly];
  return [];
}

function incompatibleProviderDragType(direction) {
  if (direction === 'input') return providerDragOutputOnly;
  if (direction === 'output') return providerDragInputOnly;
}

function providerKind(item) {
  if (Object.hasOwn(item, 'providerKind')) return item.providerKind;
  if (isSetupProduct(item)) return 'product';
  if (item.type === 'natural resource' || item.type === 'biosphere') return 'resource';
  return item.type === 'waste' || item.type === 'emission' ? item.type : '';
}

function providerDropKind(items) {
  const kinds = new Set(items.map(providerKind));
  return kinds.size === 1 ? kinds.values().next().value : '';
}

function highlightFlowDrop(target, active, kind) {
  const action = target.querySelector('.flow-drop-action');
  const labels = {
    product: { input: 'Drop to consume product', output: 'Drop to substitute production' },
    waste: { input: 'Drop to substitute waste treatment', output: 'Drop to add waste treatment' },
    resource: { input: 'Drop to consume natural resource' },
    emission: { output: 'Drop to emit to environment' },
  };
  const targetKind = target.dataset.flowDrop;
  const direction = targetKind === 'graph' ? (kind === 'emission' ? 'output' : 'input') : targetKind;
  const label = Object.hasOwn(labels, kind) ? labels[kind][direction] : '';
  target.classList.toggle('drop-active', active);
  action.textContent = active ? label || 'Drop to add flows' : '';
}

function enableFlowProviderDrag(source, activity, providers) {
  return enableProviderPointerDrag(source, activity, providers, '[data-flow-drop]', {
    accepts: (destination, items) => items.length > 0 &&
      !providerDragRestrictions(providerDropKind(items)).includes(incompatibleProviderDragType(destination.dataset.flowDrop)),
    highlight: (destination, active, items = []) => highlightFlowDrop(destination, active, providerDropKind(items)),
    autoScroll: true,
  });
}

function flowProviderSources(activity, state) {
  const details = node('details', 'inventory-column-options');
  const summary = node('summary', '', 'Find providers to drag');
  summary.prepend(node('span', 'activity-tool-icon search-icon'));
  details.append(summary);
  const form = node('form', 'project-form');
  const query = node('input');
  query.type = 'search';
  query.value = state.providerQuery ?? '';
  const kinds = node('select');
  kinds.append(new Option('Products and wastes', 'products'), new Option('Elementary flows', 'elementary'));
  kinds.value = state.providerKind ?? 'products';
  const submit = node('button', 'quiet-button', 'Find providers');
  submit.type = 'submit';
  const results = node('div', 'flow-providers');
  const render = ({ activities, total }) => {
    const options = activityOptions(activities, state.providerKind);
    const rows = dragChoiceRows(activities, (_, index) => options[index].text,
      (source, selected) => enableFlowProviderDrag(source, activity, selected));
    results.replaceChildren(...rows);
    if (!rows.length) results.append(node('p', 'muted', 'No matching providers.'));
    if (total > rows.length) results.append(node('p', 'muted', `Showing ${rows.length} of ${total} providers. Refine your search to find more.`));
  };
  form.append(settingsField('Provider search', query), settingsField('Provider type', kinds), submit);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    state.providerQuery = query.value;
    state.providerKind = kinds.value;
    try {
      state.providerResults = await request(`activities?${new URLSearchParams({ q: query.value, kind: kinds.value, providerKinds: true })}`);
      render(state.providerResults);
    } catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  if (state.providerResults) {
    details.open = true;
    render(state.providerResults);
  }
  details.append(form, results);
  return details;
}

function enableProviderDrop(target, context, direction, receive) {
  target.dataset.flowDrop = direction;
  const incompatibleType = incompatibleProviderDragType(direction);
  let scrollFrame;
  let pointer;
  function stopScrolling() {
    if (scrollFrame !== undefined) cancelAnimationFrame(scrollFrame);
    scrollFrame = undefined;
    pointer = undefined;
  }
  function scrollAtEdge() {
    scrollFrame = undefined;
    if (target.isConnected && pointer && scrollFlowDropAtEdge(target, pointer.x, pointer.y)) {
      scrollFrame = requestAnimationFrame(scrollAtEdge);
    }
  }
  function drop({ project, revision, providers }) {
    try {
      if (project !== context.project || revision !== context.revision) throw new Error('Choose providers from the current Project.');
      receive(providers);
    } catch (error) { showMessage(error.message, true); }
  }
  target.addEventListener('dragover', event => {
    const { types } = event.dataTransfer;
    if (!types.includes(providerDragType) || types.includes(incompatibleType)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    pointer = { x: event.clientX, y: event.clientY };
    if (scrollFrame === undefined) scrollFrame = requestAnimationFrame(scrollAtEdge);
    if (!target.classList.contains('drop-active')) {
      const kind = types.find(type => type.startsWith(providerDragKindPrefix))?.slice(providerDragKindPrefix.length);
      highlightFlowDrop(target, true, kind);
    }
  });
  target.addEventListener('dragleave', event => {
    if (event.relatedTarget && target.contains(event.relatedTarget)) return;
    stopScrolling();
    highlightFlowDrop(target, false);
  });
  target.addEventListener('drop', event => {
    stopScrolling();
    highlightFlowDrop(target, false);
    const { types } = event.dataTransfer;
    if (!types.includes(providerDragType) || types.includes(incompatibleType)) return;
    event.preventDefault();
    try { drop(JSON.parse(event.dataTransfer.getData(providerDragType))); }
    catch (error) { showMessage(error.message, true); }
  });
  target.addEventListener('provider-drop', event => drop(event.detail));
}

function flowTableSplit(tables, state) {
  const [output, input] = tables;
  const divider = node('div', 'flow-table-divider');
  divider.tabIndex = 0;
  divider.setAttribute('role', 'separator');
  divider.setAttribute('aria-label', 'Resize Outputs and Inputs');
  divider.setAttribute('aria-orientation', 'horizontal');
  divider.setAttribute('aria-controls', 'activity-flow-outputs');
  divider.setAttribute('aria-valuemin', '25');
  divider.setAttribute('aria-valuemax', '75');
  output.grid.id = 'activity-flow-outputs';
  const split = node('div', 'flow-tables', output.section);
  split.append(divider, input.section);
  function resize(outputShare) {
    state.flowOutputShare = Math.max(25, Math.min(75, Math.round(outputShare)));
    split.style.setProperty('--flow-output-share', state.flowOutputShare / 100);
    divider.setAttribute('aria-valuenow', state.flowOutputShare);
    divider.setAttribute('aria-valuetext', `${state.flowOutputShare}% for Outputs`);
  }
  resize(state.flowOutputShare ?? 50);
  divider.addEventListener('keydown', event => {
    const current = state.flowOutputShare;
    const values = { ArrowUp: current - 5, ArrowDown: current + 5, Home: 25, End: 75 };
    if (!Object.hasOwn(values, event.key)) return;
    event.preventDefault();
    resize(values[event.key]);
  });
  let drag;
  divider.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    drag = {
      start: event.clientY,
      share: state.flowOutputShare,
      height: parseFloat(getComputedStyle(output.grid).maxHeight) + parseFloat(getComputedStyle(input.grid).maxHeight),
    };
    divider.setPointerCapture(event.pointerId);
    divider.focus({ preventScroll: true });
  });
  divider.addEventListener('pointermove', event => {
    if (!divider.hasPointerCapture(event.pointerId) || !drag?.height) return;
    resize(drag.share + (event.clientY - drag.start) * 100 / drag.height);
  });
  divider.addEventListener('lostpointercapture', () => { drag = undefined; });
  return split;
}

function activityFlowsPanel(activity, title, elementary, selectedFlow) {
  const actions = node('div', 'activity-heading-actions');
  let titleActions = title.querySelector('.activity-heading-actions');
  const writable = !activity.readOnly && !elementary && !activity.processor && !['product', 'waste'].includes(activity.type);
  if (writable || activity.processor) {
    if (!titleActions) {
      titleActions = node('div', 'activity-heading-actions');
      title.append(titleActions);
    }
    if (writable) titleActions.prepend(button('Add flow', event => {
      if (canLeaveView()) revealActivityEditor(flowActions(activity, undefined, event.currentTarget), title);
    }, 'primary-button'));
    else titleActions.append(actionGroup('Flow tools', [button('Copy Scenario Difference File data', () => copyFlowData(activity))]));
  }
  const showSelection = activity.flows.length > 1 || Boolean(selectedFlow);
  const selection = new Map(selectedFlow ? [[selectedFlow.id, selectedFlow]] : []);
  let deleting = false;
  const selected = () => [...selection.values()];
  const selectedInTable = flow => selection.has(flow.id)
    ? selected().filter(item => item.direction === flow.direction)
    : [flow];
  const providers = flows => [...new Map(flows.filter(flow => flow.providerId)
    .map(flow => [flow.providerId, flow.providerName || flow.product]))];
  const copySelected = flows => copyFlowData(activity, undefined, flows.map(flow => flow.id));
  const canDelete = flows => writable && !deleting && flows.length > 0 && !flows.some(flow => flow.functional);
  const refreshSelectionActions = [];
  const deleteFlows = async flows => {
    if (!canDelete(flows)) return;
    if (!canLeaveView()) return;
    if (!window.confirm(`Delete ${flows.length} selected ${flows.length === 1 ? 'flow' : 'flows'} from ${activityDisplayName(activity)}?`)) return;
    const sequence = viewSequence;
    deleting = true;
    refreshActions();
    try {
      await request('flow/manage', { ...flowContext(activity), operation: 'delete',
        flows: flows.map(flow => flow.id), confirmed: true });
      if (sequence === viewSequence) await openActivity(activity.id);
    } catch (error) { showMessage(error.message, true); }
    finally { deleting = false; refreshActions(); }
  };
  function selectionActions(flows, combined = false) {
    const count = node('span', 'muted');
    const controls = node('div', 'flow-selection-actions', count);
    const suffix = combined ? ' (both tables)' : '';
    const open = button(`Open selected providers${suffix}`, () => openActivities(providers(flows())));
    const copy = button(`Copy selected for scenario file${suffix}`, () => copySelected(flows()));
    const remove = button(`Delete selected flows${suffix}`, () => deleteFlows(flows()), 'quiet-button danger-button');
    controls.append(open, copy);
    if (writable) controls.append(remove);
    const update = () => {
      const items = flows();
      controls.hidden = !items.length || (combined && new Set(items.map(flow => flow.direction)).size < 2);
      count.textContent = `${items.length} selected`;
      open.disabled = !items.some(flow => flow.providerId);
      remove.disabled = !canDelete(items);
    };
    refreshSelectionActions.push(update);
    return controls;
  }
  const refreshActions = () => refreshSelectionActions.forEach(update => update());
  if (showSelection) actions.append(selectionActions(selected, true));
  const propertyNames = [...new Set(activity.flows.flatMap(flow => Object.keys(flow.providerProperties)))].sort();
  const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
  let updateRows;
  const amountEditors = new Map(activity.flows.filter(flow => flow.editable)
    .map(flow => [flow.id, flowAmount(activity, flow, () => updateRows())]));
  const columns = [
    ['amount', 'Amount', flow => amountEditors.get(flow.id)?.form || flowAmountLabel(flow.amount), flow => flow.amount],
    ['unit', 'Unit', flow => flow.unit],
    ['product', 'Product or flow', flow => {
      const product = flow.providerId ? button(flow.product, () => openActivity(flow.providerId), 'text-button') : flow.product;
      const cell = node('div', 'flow-identity');
      const source = node('div', 'flow-provider-source');
      if (flow.providerId && !activity.readOnly && flow.providerKind) {
        const providers = () => selectedInTable(flow).filter(item => item.providerKind)
          .map(item => ({ id: item.providerId, type: item.providerType, providerKind: item.providerKind }));
        makeProviderDraggable(product, activity, providers);
        if (writable) {
          const grip = node('span', 'flow-drag-grip', '⠿');
          grip.title = `Drag ${flow.product} to Inputs or Outputs`;
          grip.setAttribute('aria-hidden', 'true');
          source.append(enableFlowProviderDrag(grip, activity, providers));
        }
      }
      const identity = node('span', 'flow-provider-label');
      const icon = activityTypeIcon(flow.providerType);
      if (icon) identity.append(icon);
      identity.append(product);
      source.append(identity);
      const details = node('div', 'flow-provider-details muted');
      if (flow.providerName && flow.providerName !== flow.product) {
        details.append(node('span', 'flow-provider-name', flow.providerName));
      }
      if (flow.providerLocation) details.append(node('span', 'flow-provider-location', flow.providerLocation));
      for (const detail of details.children) detail.title = detail.textContent;
      cell.append(source, details);
      return cell;
    }, flow => flow.product],
    ['provider', 'Provider', flow => flow.providerName],
    ['location', 'Location', flow => flow.providerLocation],
    ['type', 'Type', flow => flow.type],
    ['categories', 'Categories', flow => Array.isArray(flow.providerCategories) ? flow.providerCategories.join(' › ') : flow.providerCategories],
    ['database', 'Database', flow => flow.providerDatabase],
    ['allocation', 'Allocation factor', flow => flow.allocationFactor == null ? '' : number.format(flow.allocationFactor),
      flow => flow.allocationFactor],
    ...propertyNames.map(name => ['properties', name, flow => {
      if (!Object.hasOwn(flow.providerProperties, name)) return '';
      const property = flow.providerProperties[name];
      if (!Number.isFinite(property?.amount) || typeof property.unit !== 'string') return 'Invalid property';
      return `${number.format(property.amount)} ${property.unit}${property.normalize ? ' per amount' : ''}`;
    }, flow => {
      const amount = flow.providerProperties[name]?.amount;
      return Number.isFinite(amount) ? amount : null;
    }]),
    ['formula', 'Formula', flow => flow.formula],
    ['comment', 'Comment', flow => flow.comment],
    ['uncertainty', 'Uncertainty', flow => flow.uncertaintySummary],
    [null, 'Actions', flow => {
      const action = button('⋯', event => {
        if (!canLeaveView()) return;
        const trigger = event.currentTarget;
        const section = trigger.closest('.flow-direction');
        const editor = flowActions(activity, flow, trigger);
        const heading = editor.querySelector('h2');
        heading.tabIndex = -1;
        revealActivityEditor(editor, section.querySelector('.flow-table'), { scope: view, focus: heading });
      }, 'quiet-button flow-row-actions');
      action.title = `Actions for ${flow.providerName || flow.product || 'this flow'}`;
      action.setAttribute('aria-label', action.title);
      const controls = node('div', 'flow-row-tools', action);
      if (amountEditors.has(flow.id)) controls.append(amountEditors.get(flow.id).controls);
      for (const [value, icon, label] of [[flow.formula, 'formula', 'Formula'], [flow.comment, 'comment', 'Comment']]) {
        if (!value) continue;
        const marker = node('span', `flow-${icon}-icon`);
        marker.title = label;
        marker.setAttribute('role', 'img');
        marker.setAttribute('aria-label', label);
        controls.append(marker);
      }
      return controls;
    }],
  ];
  const rows = activity.flows.map((flow, index) => {
    const cells = columns.map(([, , render]) => render(flow));
    if (showSelection) {
      const control = node('input', 'flow-select');
      control.type = 'checkbox';
      control.checked = selection.has(flow.id);
      control.setAttribute('aria-label', `Select flow ${index + 1}: ${flow.product}, ${flow.type}`);
      cells.unshift(control);
    }
    return cells;
  });
  const headings = columns.map(([, label]) => label);
  if (showSelection) headings.unshift('Select');
  const offset = showSelection ? 1 : 0;
  const state = openViews.get(openViewKey('Activity', activity.id));
  const tables = ['output', 'input'].map((direction, index) => {
    const label = direction === 'input' ? 'Inputs' : 'Outputs';
    const grid = table(headings, index === 0 ? rows : []);
    grid.classList.add('flow-table');
    grid.querySelector('table').setAttribute('aria-label', label);
    const empty = node('p', 'empty', `No ${direction} flows.`);
    const icon = node('span', 'flow-direction-icon');
    icon.setAttribute('aria-hidden', 'true');
    const directionTitle = node('h3', '', label);
    directionTitle.prepend(icon);
    directionTitle.tabIndex = -1;
    const header = node('div', 'flow-direction-heading', directionTitle);
    const section = node('section', 'flow-direction', header);
    section.setAttribute('aria-label', label);
    section.dataset.flowDirection = direction;
    if (showSelection) section.append(selectionActions(() => selected().filter(flow => flow.direction === direction)));
    section.append(grid, empty);
    if (writable) {
      header.append(node('span', 'flow-drop-action'));
      section.append(node('p', 'flow-drop-hint', `Drop providers here to add ${direction} flows.`));
      let saving = false;
      enableProviderDrop(section, activity, direction, async providers => {
        if (saving || !canLeaveView()) return;
        const sequence = viewSequence;
        saving = true;
        try {
          const result = await request('flow/manage', { ...flowContext(activity), operation: 'drop', direction, providers });
          if (sequence === viewSequence) {
            await openActivity(activity.id);
            const destination = result.bothTables ? 'Inputs and Outputs' : label;
            showMessage(`Added ${result.created} ${result.created === 1 ? 'flow' : 'flows'} to ${destination}.`);
          }
        } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
        finally { saving = false; }
      });
    }
    return { direction, section, grid, empty, body: grid.querySelector('tbody') };
  });
  const entries = [...tables[0].body.rows].map((row, index) => {
    const flow = activity.flows[index];
    row.dataset.flowId = flow.id;
    return [row, flow];
  });
  const flowsByRow = new Map(entries);
  const chooser = flowColumnChooser(tables, columns, offset);
  state.flowSorts ??= {};
  for (const item of tables) {
    if (showSelection) enableFlowSelection(item.body, flowsByRow, selection, refreshActions);
    const sortState = (state.flowSorts[item.direction] ??= {});
    item.applySort = enableFlowSorting(item.grid.querySelector('table'), sortState, flowsByRow, columns, offset);
  }
  const split = flowTableSplit(tables, state);
  const createFunctional = canAddFunctionalFlow(activity);
  const menu = contextActions(split, 'Flow actions');
  const openMenu = event => {
    if (event.target.closest('input:not([type="checkbox"]), textarea, select, [contenteditable]')) return;
    const section = event.target.closest('.flow-direction');
    if (!section) return;
    const row = event.target.closest('tr');
    const flow = flowsByRow.get(row);
    if (!flow && (!createFunctional || row)) return;
    const flows = flow ? selectedInTable(flow) : [];
    const nodes = providers(flows);
    const options = flow ? [
      [nodes.length > 1 ? 'Open providers' : 'Open provider', () => openActivities(nodes), !nodes.length],
      ['Copy for scenario file', () => copySelected(flows)],
      [flows.length > 1 ? 'Delete flows' : 'Delete flow', () => deleteFlows(flows), !canDelete(flows)],
    ] : [];
    if (flows.some(item => ['product', 'waste'].includes(item.providerType))) {
      const processes = providers(flows.filter(item => !['emission', 'natural resource', 'biosphere'].includes(item.providerType)));
      options.splice(1, 0, [processes.length > 1 ? 'Open producing processes' : 'Open producing process',
        () => openActivitySelection(projectContext(activity), processes.map(([id]) => id)), !processes.length]);
    }
    if (createFunctional) {
      options.push(['Create product', () => openFunctionalFlowEditor(activity, title, 'product')],
        ['Create waste', () => openFunctionalFlowEditor(activity, title, 'waste')]);
    }
    const anchor = event.type === 'keydown' ? event.target
      : row?.querySelector('.flow-row-actions') || section.querySelector('h3');
    event.preventDefault();
    menu.show(anchor, event, options);
  };
  split.addEventListener('contextmenu', openMenu);
  split.addEventListener('keydown', event => {
    if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) openMenu(event);
  });
  split.append(menu.menu);
  const tablesByDirection = Object.fromEntries(tables.map(item => [item.direction, item]));
  updateRows = () => {
    for (const [row, flow] of entries) {
      const { body, applyColumns } = tablesByDirection[flow.direction];
      if (row.parentElement !== body) {
        body.append(row);
        applyColumns(row);
      }
    }
    for (const item of tables) {
      item.empty.hidden = Boolean(item.body.rows.length);
      item.applySort();
    }
    split.classList.toggle('flow-tables-adjustable', tables.some(item => item.body.rows.length >= 8));
    refreshActions();
  };
  updateRows();
  const tools = node('div', 'flow-tools');
  if (writable) tools.append(flowProviderSources(activity, state));
  tools.append(chooser);
  return panel('Flows', [tools, split], actions.childElementCount ? actions : null);
}

function enableFlowSelection(body, flowsByRow, selection, refreshActions) {
  let anchor;
  const rowOf = control => control.closest('tr');
  const controlOf = row => row.querySelector('.flow-select');
  function select(rows, checked) {
    for (const row of rows) {
      const flow = flowsByRow.get(row);
      controlOf(row).checked = checked;
      if (checked) selection.set(flow.id, flow);
      else selection.delete(flow.id);
    }
    refreshActions();
  }
  function choose(control, extend, checked) {
    const row = rowOf(control);
    if (extend && anchor?.parentElement === body) {
      const start = Math.min(anchor.sectionRowIndex, row.sectionRowIndex);
      const end = Math.max(anchor.sectionRowIndex, row.sectionRowIndex);
      select([...body.rows].slice(start, end + 1), controlOf(anchor).checked);
    } else {
      anchor = row;
      select([row], checked);
    }
  }
  body.addEventListener('click', event => {
    if (event.target.matches('.flow-select')) choose(event.target, event.shiftKey, event.target.checked);
  });
  body.addEventListener('keydown', event => {
    const control = event.target;
    if (!control.matches('.flow-select') || event.altKey) return;
    const command = event.ctrlKey || event.metaKey;
    if (command && !event.shiftKey && event.key.toLowerCase() === 'a') {
      event.preventDefault();
      select(body.rows, true);
    } else if (!command && event.shiftKey && event.key === ' ') {
      event.preventDefault();
      choose(control, true, !control.checked);
    } else if (!command && !event.shiftKey && ['ArrowUp', 'ArrowDown'].includes(event.key)) {
      event.preventDefault();
      const offset = event.key === 'ArrowUp' ? -1 : 1;
      const next = body.rows.item(rowOf(control).sectionRowIndex + offset);
      if (next) controlOf(next).focus();
    }
  });
}

function enableFlowSorting(table, state, flowsByRow, columns, offset) {
  const header = table.tHead.rows[0];
  const body = table.tBodies[0];
  const headings = new Map();
  const identityHeading = header.querySelector('th[data-flow-column="product"]');
  identityHeading.setAttribute('aria-label', 'Product or flow');
  const apply = () => {
    const sort = state.flowSort;
    const heading = headings.get(sort?.key);
    if (!heading) return;
    const order = sort.ascending ? 1 : -1;
    const sorted = [...body.rows].map(row => ({ row, value: heading.value(flowsByRow.get(row)) })).sort((left, right) => {
      const a = left.value, b = right.value;
      if (a == null || a === '') return b == null || b === '' ? 0 : 1;
      if (b == null || b === '') return -1;
      if (typeof a === 'number' && typeof b === 'number') return (a - b) * order;
      const first = String(a), second = String(b);
      return first === second ? 0 : (first < second ? -1 : 1) * order;
    });
    for (const [key, { cell, indicators }] of headings) {
      cell.removeAttribute('aria-sort');
      const active = key === sort.key;
      if (active) cell.setAttribute('aria-sort', sort.ascending ? 'ascending' : 'descending');
      for (const indicator of indicators) indicator.textContent = active ? (sort.ascending ? ' ↑' : ' ↓') : '';
    }
    for (const [index, { row }] of sorted.entries()) {
      if (body.rows[index] !== row) body.insertBefore(row, body.rows[index]);
    }
  };
  for (const [index, [name, label, render, value = render]] of columns.entries()) {
    if (!name) continue;
    const key = JSON.stringify([name, label]);
    const cell = header.cells[index + offset];
    const indicators = [];
    const sortColumn = () => {
      state.flowSort = { key, ascending: state.flowSort?.key !== key || !state.flowSort.ascending };
      apply();
    };
    const control = (className) => {
      const indicator = node('span');
      indicator.setAttribute('aria-hidden', 'true');
      indicators.push(indicator);
      const target = button(label, sortColumn, className);
      target.append(indicator);
      return target;
    };
    cell.replaceChildren(control('text-button'));
    if (name === 'provider' || name === 'location') {
      const compact = control('text-button flow-identity-sort');
      compact.dataset.flowSort = name;
      compact.setAttribute('aria-label', `Sort by ${label}`);
      identityHeading.append(compact);
    }
    headings.set(key, { cell, indicators, value });
  }
  apply();
  return apply;
}

const legacyFlowColumnsKey = 'activity-hub-flow-columns';

function legacyFlowColumns(direction) {
  const value = localStorage.getItem(`${legacyFlowColumnsKey}-${direction}`) ?? localStorage.getItem(legacyFlowColumnsKey);
  return value?.split(',').filter(Boolean);
}

async function migrateFlowColumns(appearance) {
  const saved = (appearance.flow_columns ??= {});
  for (const direction of ['input', 'output']) {
    const columns = legacyFlowColumns(direction);
    if (columns && !Object.hasOwn(saved, direction)) {
      saved[direction] = (await request('settings/flow-columns', { direction, columns })).columns;
    }
    localStorage.removeItem(`${legacyFlowColumnsKey}-${direction}`);
  }
  localStorage.removeItem(legacyFlowColumnsKey);
}

function flowColumnChooser(tables, columns, offset) {
  const choices = node('div', 'flow-column-choices');
  const options = optionDisclosure('Flow columns', choices);
  options.classList.add('inventory-column-options');
  options.querySelector('summary').prepend(node('span', 'activity-tool-icon columns-icon'));
  const groups = new Map();
  for (const [index, [name, label]] of columns.entries()) {
    if (!name) continue;
    if (!groups.has(name)) groups.set(name, { label: name === 'properties' ? 'Product properties' : label, indices: [] });
    groups.get(name).indices.push(index + offset);
  }
  const defaultColumns = ['amount', 'unit', 'product', 'provider', 'location', 'type'];
  const customized = new Set();
  for (const table of tables) {
    const { direction } = table;
    let visible = new Set(preferences.appearance.flow_columns?.[direction] ??
      legacyFlowColumns(direction) ?? defaultColumns);
    const directionName = table.section.getAttribute('aria-label');
    const fields = node('fieldset', '', node('legend', '', directionName));
    const grid = table.body.closest('table');
    const controls = new Map();
    const setCells = (row, name, indices) => {
      for (const index of indices) {
        const cell = row.cells[index];
        cell.dataset.flowColumn = name;
        cell.hidden = !visible.has(name);
      }
    };
    table.applyColumns = row => {
      for (const [name, { indices }] of groups) setCells(row, name, indices);
    };
    const applyVisibility = () => {
      grid.toggleAttribute('data-inline-flow-identity', visible.has('product'));
      grid.toggleAttribute('data-show-flow-provider', visible.has('provider'));
      grid.toggleAttribute('data-show-flow-location', visible.has('location'));
      for (const row of grid.rows) table.applyColumns(row);
      const widths = offset ? ['var(--flow-select-width)'] : [];
      for (const [name] of columns) {
        if (!name) widths.push('var(--flow-actions-width)');
        else if (visible.has(name)) widths.push(`var(--flow-${name}-width, var(--flow-metadata-width))`);
      }
      grid.style.setProperty('--flow-table-min-width', `calc(${widths.join(' + ')})`);
      if ([...groups.keys()].some(name => visible.has(name) !== defaultColumns.includes(name))) customized.add(directionName);
      else customized.delete(directionName);
      describeOptions(options, customized.size ? `Custom columns · ${[...customized].join(' and ')}` : '');
    };
    applyVisibility();
    for (const [name, { label }] of groups) {
      const [field, toggle] = settingCheckbox(label, visible.has(name));
      controls.set(name, toggle);
      toggle.addEventListener('change', async () => {
        const focused = document.activeElement === toggle;
        fields.disabled = true;
        try {
          const { columns: saved } = await request('settings/flow-columns', {
            direction, column: name, visible: toggle.checked, columns: [...visible],
          }, true);
          (preferences.appearance.flow_columns ??= {})[direction] = saved;
          visible = new Set(saved);
          applyVisibility();
        } catch (error) { showMessage(error.message, true); }
        finally {
          for (const [column, control] of controls) control.checked = visible.has(column);
          fields.disabled = false;
          if (focused && toggle.isConnected && document.activeElement === document.body) {
            toggle.focus({ preventScroll: true });
          }
        }
      });
      fields.append(field);
    }
    choices.append(fields);
  }
  return options;
}

async function copyFlowData(activity, flow, flows) {
  try {
    const text = request('flow/manage', { ...flowContext(activity, flow), flows, operation: 'copy-sdf' })
      .then(result => result.text);
    await copyText(text);
    showMessage('Scenario Difference File data copied.');
  } catch (error) { showMessage(error.message, true); }
}

function flowActions(activity, flow, trigger) {
  const contents = node('div');
  const actions = node('div', 'project-form');
  const context = flowContext(activity, flow);
  const update = async fields => {
    await request('flow/manage', { ...context, ...fields });
    openActivity(activity.id);
  };
  if (flow) {
    actions.append(button('Copy Scenario Difference File data', () => copyFlowData(activity, flow)),
      button('Uncertainty and pedigree', () => {
        if (!canLeaveView()) return;
        uncertaintyEditor(flow, activity.readOnly ? undefined : update).then(form => contents.replaceChildren(actions, form))
          .catch(error => showMessage(error.message, true));
      }));
    if (activity.readOnly && flow.formula) {
      const formula = node('dl', 'output-metadata');
      formula.append(node('dt', '', 'Formula'), node('dd', '', flow.formula));
      contents.append(formula);
    }
  }
  if (!activity.readOnly) {
    if (!flow?.functional) contents.append(flowProviderForm(activity, flow, update));
    if (flow) actions.append(button(flow.formula ? 'Edit or clear formula' : 'Set formula', () => {
      if (!canLeaveView()) return;
      contents.replaceChildren(actions, flowFormulaForm(activity, flow));
    }));
    if (flow) actions.append(button('Edit comment', () => {
      if (!canLeaveView()) return;
      const form = flowCommentForm(activity, flow);
      contents.replaceChildren(actions, form);
      form.querySelector('textarea').focus();
    }));
    if (flow && !flow.functional) actions.append(button('Delete flow', async () => {
      if (!canLeaveView()) return;
      if (!window.confirm(`Delete this ${flow.type} flow for ${flow.product}?`)) return;
      try { await update({ operation: 'delete', confirmed: true }); }
      catch (error) { showMessage(error.message, true); }
    }));
  }
  if (flow) contents.prepend(actions);
  const dismiss = () => {
    if (!canLeaveView()) return;
    editor.remove();
    trigger.focus();
  };
  const editor = panel(flow ? flow.providerName || flow.product : 'Add flow', contents, frameCloseButton(dismiss));
  editor.classList.toggle('exchange-editor', Boolean(flow));
  editor.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !event.defaultPrevented) {
      event.preventDefault();
      dismiss();
    }
  });
  return editor;
}

function flowCommentForm(activity, flow, onSave = () => openActivity(activity.id)) {
  const form = node('form', 'project-form');
  const comment = node('textarea');
  comment.value = flow.comment;
  const save = node('button', 'primary-button', 'Save comment');
  save.type = 'submit';
  save.disabled = true;
  const draft = `comment-${flow.id}`;
  comment.addEventListener('input', () => {
    save.disabled = comment.value === flow.comment;
    setDraft(activity, draft, !save.disabled);
  });
  form.append(settingsField('Comment', comment), save);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    comment.disabled = save.disabled = true;
    try {
      await request('flow/manage', { ...flowContext(activity, flow), operation: 'comment',
        comment: comment.value, previous: flow.comment });
      setDraft(activity, draft, false);
      await onSave();
    } catch (error) { showMessage(error.message, true); }
    finally { comment.disabled = false; save.disabled = comment.value === flow.comment; }
  });
  return form;
}

function flowFormulaForm(activity, flow, onSave = () => openActivity(activity.id)) {
  const form = node('form', 'project-form');
  const formula = node('input');
  formula.value = flow.formula;
  const draft = `formula-${flow.id}`;
  const trackDraft = () => setDraft(activity, draft, formula.value !== flow.formula);
  formula.addEventListener('input', trackDraft);
  const [keepField, keep] = settingCheckbox('Keep calculated amount when clearing', true);
  keepField.hidden = !flow.formula;
  const submit = node('button', 'primary-button', 'Apply formula');
  submit.type = 'submit';
  if (flow.formula && !flow.formulaIndexed) form.append(node('p', 'muted', 'This formula is missing from the parameter index. Save it to rebuild the link, or clear it to edit the amount.'));
  form.append(formulaSuggestions(formula, () => ({ ...projectContext(activity), scope: 'activity', activity: activity.id })),
    keepField, submit);
  if (flow.formula) form.append(button('Clear formula', () => {
    formula.value = '';
    trackDraft();
    form.requestSubmit();
  }));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submit.disabled) return;
    formula.disabled = submit.disabled = true;
    try {
      await request('parameters', { ...flowContext(activity, flow), operation: 'flow-formula',
        formula: formula.value, previous: flow.formula, keepAmount: keep.checked });
      setDraft(activity, draft, false);
      await onSave();
    } catch (error) { showMessage(error.message, true); }
    finally { formula.disabled = submit.disabled = false; }
  });
  return form;
}

function flowProviderForm(activity, flow, update) {
  const form = node('form', 'project-form');
  const type = node('select');
  const kinds = ['technosphere', 'biosphere', 'production', 'substitution', 'generic consumption', 'generic production'];
  type.append(...kinds.map(kind => new Option(kind[0].toUpperCase() + kind.slice(1), kind)));
  type.append(new Option('Input link (product or waste)', 'input-link'), new Option('Output link (product or waste)', 'output-link'));
  if (kinds.includes(flow?.type)) type.value = flow.type;
  const amount = node('input');
  amount.type = 'number';
  amount.step = 'any';
  amount.value = '1';
  amount.required = !flow;
  const query = node('input');
  query.type = 'search';
  const matchField = node('select');
  matchField.append(new Option('Search all providers', ''), new Option('Provider name', 'name'), new Option('Product', 'product'),
    new Option('Location', 'location'), new Option('Database', 'database'), new Option('Categories', 'categories'));
  const provider = node('select');
  provider.required = true;
  provider.append(new Option(flow ? `${flow.product} · ${flow.providerDatabase}` : 'Find a provider', flow?.providerId || ''));
  const currentMatch = () => ({ matchField: matchField.value, previousProvider: flow?.providerId });
  matchField.addEventListener('change', () => {
    query.disabled = type.disabled = Boolean(matchField.value);
    provider.replaceChildren(new Option('Find a provider', ''));
  });
  const match = button('Find providers', async () => {
    const matching = currentMatch();
    match.disabled = matchField.disabled = true;
    try {
      const kind = type.value === 'biosphere' ? 'elementary' : 'products';
      const { activities, total } = matching.matchField
        ? await request('flow/manage', { ...flowContext(activity, flow), ...matching, operation: 'relink-candidates' })
        : await request(`activities?${new URLSearchParams({ q: query.value, kind })}`);
      const options = activityOptions(activities, kind);
      if (matching.matchField === 'categories') {
        for (const [index, option] of options.entries()) {
          const categories = activities[index].categories;
          if (categories?.length) option.text += ` · ${Array.isArray(categories) ? categories.join(' › ') : categories}`;
        }
      }
      provider.replaceChildren(new Option(total ? `Choose a provider (${total} matches)` : 'No matches', ''), ...options);
      provider.focus();
    } catch (error) { showMessage(error.message, true); }
    finally { match.disabled = matchField.disabled = false; }
  });
  const submit = node('button', 'primary-button', flow ? 'Relink flow' : 'Add flow');
  submit.type = 'submit';
  if (flow?.providerId && flow.type !== 'production') form.append(settingsField('Change only', matchField));
  form.append(settingsField('Flow type', type), settingsField('Provider name', query), match, settingsField('Provider', provider));
  if (!flow) form.append(settingsField('Amount', amount));
  form.append(submit);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try { await update({ ...currentMatch(), operation: flow ? 'relink' : 'create', type: type.value, provider: provider.value, amount: amount.valueAsNumber }); }
    catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  return form;
}

async function uncertaintyEditor(flow, update, includePedigree = true) {
  const { distributions, pedigreeFields } = await request('uncertainty/options');
  const container = node('div');
  const form = node('form', 'project-form');
  const distribution = node('select');
  distribution.append(...distributions.map(value => new Option(value.name, value.id)));
  distribution.value = flow.uncertainty['uncertainty type'] || 0;
  const fields = node('div', 'project-form');
  const [negativeField, negative] = settingCheckbox('Negative', flow.negative ?? Boolean(flow.uncertainty.negative));
  const [pedigreeToggle, usePedigree] = settingCheckbox('Use pedigree', Boolean(flow.pedigree));
  const pedigree = node('div', 'project-form');
  const inputs = new Map();
  const scores = new Map();
  for (const key of pedigreeFields) {
    const input = node('input');
    input.type = 'number';
    input.min = key === 'basic uncertainty' ? '0.000001' : '1';
    input.max = key === 'basic uncertainty' ? '' : '5';
    input.step = key === 'basic uncertainty' ? 'any' : '1';
    input.value = flow.pedigree?.[key] ?? 1;
    scores.set(key, input);
    pedigree.append(settingsField(key[0].toUpperCase() + key.slice(1), input));
  }
  const refresh = () => {
    fields.replaceChildren();
    inputs.clear();
    const selected = distributions.find(item => item.id === Number(distribution.value));
    for (const { key, label } of selected.fields) {
      const input = node('input');
      input.type = 'number';
      input.step = 'any';
      input.value = flow.uncertainty[key] ?? (key === 'loc' ? flow.amount : '');
      inputs.set(key, input);
      fields.append(settingsField(label, input));
    }
  };
  const updatePedigree = () => { pedigree.hidden = !usePedigree.checked; };
  usePedigree.addEventListener('change', updatePedigree);
  distribution.addEventListener('change', refresh);
  refresh();
  updatePedigree();
  const values = () => ({
    uncertainty: { 'uncertainty type': Number(distribution.value), negative: negative.checked, ...Object.fromEntries(
      [...inputs].filter(([, input]) => input.value).map(([key, input]) => [key, input.valueAsNumber]),
    ) },
    pedigree: usePedigree.checked ? Object.fromEntries([...scores].map(([key, input]) => [key, input.valueAsNumber])) : null,
    clearPedigree: !usePedigree.checked,
  });
  const preview = node('div', 'uncertainty-chart');
  const plot = button('Preview distribution', async () => {
    try {
      const curve = await request('uncertainty/preview', values());
      preview.replaceChildren(distributionChart(curve, flow.unit));
    } catch (error) { showMessage(error.message, true); }
  });
  form.append(settingsField('Distribution', distribution), fields, negativeField);
  if (includePedigree) form.append(pedigreeToggle, pedigree);
  form.append(plot);
  const save = update && node('button', 'primary-button', 'Save uncertainty');
  if (save) {
    save.type = 'submit';
    form.append(save);
  } else {
    distribution.disabled = negative.disabled = usePedigree.disabled = true;
    for (const input of [...inputs.values(), ...scores.values()]) input.readOnly = true;
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!save) return;
    save.disabled = true;
    try { await update({ operation: 'uncertainty', ...values() }); }
    catch (error) { showMessage(error.message, true); }
    finally { save.disabled = false; }
  });
  container.append(form, preview);
  return container;
}

function distributionChart({ points, kind }, unit) {
  if (!points.length) return node('p', 'muted', 'This distribution has no density curve.');
  const chart = svgNode('svg', { viewBox: '0 0 550 190', role: 'img', 'aria-label': `Uncertainty distribution in ${unit || 'amount'}` });
  const xs = points.map(point => point[0]);
  const lower = Math.min(...xs);
  const upper = Math.max(...xs);
  const max = Math.max(...points.map(point => point[1])) || 1;
  const x = value => 44 + (value - lower) / (upper - lower || 1) * 464;
  const y = value => 151 - value / max * 130;
  chart.append(svgNode('line', { x1: 33, x2: 524, y1: 152, y2: 152, stroke: 'var(--edge)' }));
  if (kind === 'bar') {
    for (const [value, density] of points) chart.append(svgNode('line', { x1: x(value), x2: x(value), y1: 151, y2: y(density), stroke: 'var(--positive-bar)', 'stroke-width': 4 }));
  } else chart.append(svgNode('polyline', { points: points.map(([value, density]) => `${x(value)},${y(density)}`).join(' '), fill: 'none', stroke: 'var(--positive-bar)', 'stroke-width': 2 }));
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 4 });
  chart.append(svgNode('text', { x: 44, y: 175, fill: 'var(--muted)' }, format.format(lower)),
    svgNode('text', { x: 508, y: 175, fill: 'var(--muted)', 'text-anchor': 'end' }, format.format(upper)),
    svgNode('text', { x: 276, y: 175, fill: 'var(--muted)', 'text-anchor': 'middle' }, unit || 'Amount'));
  return chart;
}

function allocationPanel(activity) {
  const content = node('div');
  const factor = value => value == null ? '—' : new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 }).format(value);
  const propertyNames = [...new Set(activity.products.flatMap(product => Object.keys(product.properties)))].sort();
  content.append(table(['Product', 'Allocation factor', 'Substitution factor', ...propertyNames], activity.products.map(product => [
    product.product, factor(product.allocationFactor), factor(product.substitutionFactor), ...propertyNames.map(name => {
      const entry = product.properties[name];
      return entry ? `${factor(entry.amount)} ${entry.unit}${entry.normalize ? ' per amount' : ''}` : '—';
    }),
  ])));
  if (activity.readOnly) return panel(`Allocation · ${activity.allocation.basis}`, content);
  const save = async fields => {
    await request('activity/allocation', { ...flowContext(activity), ...fields });
    openActivity(activity.id);
  };
  const form = node('form', 'project-form');
  const basis = node('select');
  basis.append(...activity.allocation.options.map(option => new Option(option, option)));
  basis.value = activity.allocation.basis;
  const updateBasis = node('button', 'quiet-button', 'Apply allocation');
  updateBasis.type = 'submit';
  form.append(settingsField('Allocation basis', basis), updateBasis);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    updateBasis.disabled = true;
    try { await save({ operation: 'basis', name: basis.value }); }
    catch (error) { showMessage(error.message, true); }
    finally { updateBasis.disabled = false; }
  });
  const propertyControls = node('div', 'project-form');
  const propertySelect = node('select');
  propertySelect.append(new Option('New property', ''), ...propertyNames.map(name => new Option(name, name)));
  const editor = node('div');
  propertyControls.append(settingsField('Product property', propertySelect), button('Edit property', () => {
    editor.replaceChildren(allocationPropertyForm(activity, propertySelect.value, save));
    editor.querySelector('input').focus();
  }));
  const factors = node('form', 'project-form');
  const product = node('select');
  product.append(...activity.products.map(item => new Option(item.product, item.id)));
  const kind = node('select');
  kind.append(new Option('Substitution factor', 'substitution'));
  if (activity.allocation.basis === 'manual') kind.append(new Option('Allocation factor', 'manual'));
  const amount = node('input');
  amount.type = 'number';
  amount.step = 'any';
  amount.required = true;
  const submit = node('button', 'quiet-button', 'Save factor');
  submit.type = 'submit';
  factors.append(settingsField('Product', product), settingsField('Factor type', kind), settingsField('New factor', amount), submit);
  const setAmount = () => {
    const current = activity.products.find(item => item.id === product.value);
    amount.value = (kind.value === 'manual' ? current.allocationFactor : current.substitutionFactor) ?? 0;
  };
  product.addEventListener('change', setAmount);
  kind.addEventListener('change', setAmount);
  setAmount();
  factors.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try { await save({ operation: kind.value, product: product.value, amount: amount.valueAsNumber }); }
    catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  content.append(optionDisclosure('Edit allocation', form, propertyControls, editor, factors));
  return panel(`Allocation · ${activity.allocation.basis}`, content);
}

function allocationPropertyForm(activity, previous, save) {
  const form = node('form', 'project-form');
  const structure = activity.products.find(product => product.properties[previous])?.properties[previous];
  const name = node('input');
  name.required = true;
  name.value = previous;
  const unit = node('input');
  unit.required = true;
  unit.value = structure?.unit || '';
  const [normalizeField, normalize] = settingCheckbox('Per amount', structure?.normalize ?? true);
  const amounts = new Map();
  for (const product of activity.products) {
    const field = node('input');
    field.type = 'number';
    field.step = 'any';
    field.required = true;
    field.value = product.properties[previous]?.amount ?? 1;
    amounts.set(product.id, field);
    form.append(settingsField(product.product, field));
  }
  form.prepend(settingsField('Property name', name), settingsField('Unit', unit), normalizeField);
  const submit = node('button', 'primary-button', 'Save property');
  submit.type = 'submit';
  form.append(submit);
  if (previous) form.append(button('Remove property', async () => {
    if (!window.confirm(`Remove the product property “${previous}”?`)) return;
    try { await save({ operation: 'remove', name: previous }); }
    catch (error) { showMessage(error.message, true); }
  }));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try { await save({ operation: 'property', previous, name: name.value, unit: unit.value, normalize: normalize.checked,
      amounts: Object.fromEntries([...amounts].map(([id, field]) => [id, field.valueAsNumber])),
    }); }
    catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  return form;
}

function activityDisplayName(activity) {
  if (activity.type === 'product' || activity.type === 'waste') return activity.referenceProduct || activity.product || activity.name;
  return activity.name || activity.product;
}

function activityTypeLabel(type) {
  const labels = {
    processwithreferenceproduct: 'Process with reference product',
    nonfunctional: 'Nonfunctional process',
    multifunctional: 'Multifunctional process',
  };
  return Object.hasOwn(labels, type) ? labels[type] : type;
}

function activityIcon(name, label = '') {
  const icon = node('img', 'activity-icon');
  icon.src = `/icons/${name}.png`;
  icon.alt = label;
  if (label) icon.title = label;
  return icon;
}

const activityTypeIcons = new Map([
  ['process', 'process'], ['processwithreferenceproduct', 'processproduct'],
  ['multifunctional', 'process'], ['nonfunctional', 'process'], ['product', 'product'], ['waste', 'waste'],
  ['emission', 'biosphere'], ['natural resource', 'biosphere'], ['biosphere', 'biosphere'],
]);

function activityTypeIcon(type, labelled = true) {
  const name = activityTypeIcons.get(type);
  return name ? activityIcon(name, labelled ? activityTypeLabel(type) : '') : null;
}

function consumersPanel(activity) {
  const columns = [[null, 'Select'], ['amount', 'Amount'], ['unit', 'Unit'], ['product', 'Product or flow'], ['name', 'Process'],
    ['location', 'Location'], ['database', 'Database']];
  const content = node('div');
  const selection = new Map();
  const hidden = new Set();
  const collapsed = new Set();
  const openSelected = button('Open selected consumers', () => openActivities(
    [...selection.values()].map(item => [item.id, item.name])));
  const batchActions = tableBatchActions(openSelected);
  let page = activity;
  let state = { sort: 'name', direction: 'asc', group: '', filters: new Map() };
  let busy = false;

  const options = tableColumnOptions(columns.slice(1), {
    title: 'Consumer table options', filterLabel: 'Filter consumer column', groupLabel: 'Group consumers by',
    initialFilter: 'name', state: () => state, hidden, render, allowHideAll: true,
    change: changes => load(0, { ...state, ...changes }),
  });
  const section = panel('Consumers', [options.details, batchActions.element, content]);

  async function load(offset, next = state, focus) {
    if (busy) return false;
    busy = true;
    options.setBusy(true);
    content.setAttribute('aria-busy', 'true');
    try {
      const params = new URLSearchParams({ ...projectContext(activity), id: activity.id, offset,
        sort: next.sort, direction: next.direction, group: next.group, filters: JSON.stringify(Object.fromEntries(next.filters)) });
      const response = await request(`activity/consumers?${params}`);
      if (!section.isConnected) return false;
      page = response;
      if (state.group !== next.group) collapsed.clear();
      state = next;
      options.refresh();
      render(focus);
      return true;
    } catch (error) {
      if (section.isConnected) showMessage(error.message, true);
      return false;
    } finally {
      content.removeAttribute('aria-busy');
      options.setBusy(false);
      busy = false;
    }
  }

  function render(focus) {
    const visible = columns.filter(([field]) => !hidden.has(field));
    const rows = page.consumers.map((item, index) => {
      const control = node('input');
      control.type = 'checkbox';
      control.checked = selection.has(item.exchangeId);
      control.setAttribute('aria-label', `Select exchange ${page.offset + index + 1} to ${item.name}`);
      control.addEventListener('change', () => {
        if (control.checked) selection.set(item.exchangeId, item);
        else selection.delete(item.exchangeId);
        batchActions.update(selection.size);
      });
      return visible.map(([field]) => {
        if (!field) return control;
        if (field === 'amount') return flowAmountLabel(item.amount);
        if (field === 'name') return button(item.name, () => openActivity(item.id), 'text-button');
        return item[field];
      });
    });
    const grid = table(visible.map(([, title]) => title), rows);
    grid.classList.add('consumer-table');
    grid.querySelector('table').setAttribute('aria-label', 'Consumer exchanges');
    const amountColumn = visible.findIndex(([field]) => field === 'amount');
    if (amountColumn >= 0) {
      for (const row of grid.querySelector('table').rows) row.cells[amountColumn].classList.add('numeric');
    }
    const heading = grid.querySelectorAll('th');
    let focusTarget;
    for (const [index, [field, label]] of visible.entries()) {
      if (!field) continue;
      const active = field === state.sort;
      const ascending = state.direction === 'asc';
      const header = button(label, () => load(0, { ...state, sort: field, direction: active && ascending ? 'desc' : 'asc' }, field), 'text-button');
      if (state.filters.has(field)) {
        const marker = node('span', '', ' ·');
        marker.setAttribute('aria-hidden', 'true');
        header.append(marker);
        header.title = 'Filtered: ' + state.filters.get(field);
      }
      if (active) {
        const marker = node('span', '', ascending ? ' ↑' : ' ↓');
        marker.setAttribute('aria-hidden', 'true');
        header.append(marker);
        heading[index].setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
      }
      heading[index].replaceChildren(header);
      if (field === focus) focusTarget = header;
    }
    if (state.group) addTableGroups(grid, page.consumers.map(item => [String(item[state.group] ?? '')]), collapsed);
    content.replaceChildren(grid);
    if (!rows.length) content.append(node('p', 'empty', 'No consumer exchanges match.'));
    const end = page.offset + page.consumers.length;
    const total = page.consumerFlowCount.toLocaleString();
    const range = page.consumers.length ? `${page.offset + 1}–${end} of ${total} exchanges` : `${total} exchanges`;
    const paging = node('div', 'pagination', node('span', 'muted', range));
    if (page.offset || end < page.consumerFlowCount) {
      const previous = button('Previous', () => load(Math.max(0, page.offset - 100), state, 'previous'));
      const next = button('Next', () => load(end, state, 'next'));
      previous.disabled = page.offset === 0;
      next.disabled = end >= page.consumerFlowCount;
      paging.append(previous, next);
      if (focus === 'previous' || focus === 'next') focusTarget = (focus === 'next' ? [next, previous] : [previous, next]).find(control => !control.disabled);
    }
    content.append(paging);
    focusTarget?.focus({ preventScroll: true });
  }

  render();
  return section;
}

function revealActivityEditor(editor, anchor, { scope = anchor.parentElement, focus = editor.querySelector('input, select') } = {}) {
  const previous = scope?.querySelector('.activity-editor');
  if (drafts.has(previous) && !window.confirm('Discard unsaved edits?')) return;
  previous?.remove();
  editor.classList.add('activity-editor');
  anchor.after(editor);
  focus?.focus();
}

function canAddFunctionalFlow(activity) {
  return !activity.readOnly && ['process', 'multifunctional', 'nonfunctional'].includes(activity.type) &&
    project.databases.some(db => db.name === activity.database && db.backend === 'functional_sqlite');
}

function openFunctionalFlowEditor(activity, title, type) {
  if (!canLeaveView()) return;
  const types = type ? [type] : ['product', 'waste'];
  const editor = activityEditor({ database: activity.database, create: true, processor: activity.id,
    location: activity.location }, types, type ? activity.id : undefined);
  revealActivityEditor(editor, title);
}

function activityEditor(activity, types, returnTo) {
  const context = projectContext();
  const form = node('form', 'project-form');
  const type = node('select');
  type.append(...types.map(value => new Option(value[0].toUpperCase() + value.slice(1), value)));
  if (types.includes(activity.type)) type.value = activity.type;
  const name = node('input');
  const unit = node('input');
  const product = node('input');
  const location = node('input');
  const categories = node('input');
  const classifications = node('textarea');
  const description = node('textarea');
  name.value = activity.name || '';
  unit.value = activity.unit || 'kilogram';
  product.value = activity.referenceProduct || '';
  location.value = activity.location || '';
  categories.value = activity.categories?.join(', ') || '';
  classifications.value = activity.classifications?.map(pair => pair.join(': ')).join('\n') || '';
  description.value = activity.description || '';
  classifications.placeholder = 'Each line: system: value';
  const nameField = settingsField('Name', name);
  const unitField = settingsField('Unit', unit);
  const productField = settingsField('Reference product', product);
  const locationField = suggestionField('Location', location, async () => {
    const { locations } = await request('activities/locations?' + new URLSearchParams(context));
    return locations.map(name => ({ name }));
  }, choices => choices.filter(choice => choice.name.toLowerCase().startsWith(location.value.trim().toLowerCase())),
    name => { location.value = name; });
  const categoriesField = settingsField('Categories, separated by commas', categories);
  const classificationsField = settingsField('Classifications', classifications);
  const descriptionField = settingsField('Description', description);
  const updateFields = () => {
    const kind = type.value || activity.type;
    const elementary = ['emission', 'natural resource', 'biosphere'].includes(kind);
    const existingProduct = !activity.create && ['product', 'waste'].includes(kind);
    const functionalProcess = !activity.create && ['process', 'multifunctional', 'nonfunctional'].includes(kind) &&
      project.databases.some(db => db.name === activity.database && db.backend === 'functional_sqlite');
    nameField.hidden = existingProduct;
    unitField.hidden = functionalProcess;
    productField.hidden = elementary || functionalProcess || Boolean(activity.processor);
    locationField.hidden = elementary || existingProduct;
    categoriesField.hidden = !elementary;
    classificationsField.hidden = descriptionField.hidden = elementary || existingProduct;
    name.required = !nameField.hidden;
    unit.required = !unitField.hidden;
  };
  type.addEventListener('change', updateFields);
  updateFields();
  const submit = node('button', 'primary-button', activity.create ? 'Create' : 'Save details');
  submit.type = 'submit';
  if (types.length) form.append(settingsField('Activity type', type));
  form.append(nameField, unitField, productField, locationField, categoriesField, classificationsField, descriptionField,
    submit, button('Cancel', () => form.closest('.activity-editor').remove()));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const fields = { ...context, operation: activity.create ? 'create' : 'edit', id: activity.id,
      database: activity.database, processor: activity.processor, type: type.value || activity.type };
    if (!nameField.hidden) fields.name = name.value;
    if (!unitField.hidden) fields.unit = unit.value;
    if (!productField.hidden) fields['reference product'] = product.value;
    if (!locationField.hidden) fields.location = location.value;
    if (!categoriesField.hidden) fields.categories = categories.value.split(',').map(value => value.trim()).filter(Boolean);
    if (!classificationsField.hidden) fields.classifications = classifications.value.split('\n').filter(line => line.trim())
      .map(line => [line.split(':', 1)[0].trim(), line.split(':').slice(1).join(':').trim()]);
    if (!descriptionField.hidden) fields.comment = description.value;
    submit.disabled = true;
    try {
      const updated = await request('activity/manage', fields);
      setEditorDraft(form, false);
      showMessage(activity.create ? 'Activity created.' : 'Activity details saved.');
      openActivity(returnTo ?? updated.id);
    } catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  return trackEditorDraft(panel(activity.create ? 'New Activity' : 'Edit Activity details', form));
}

function activityCopyForm(activity, destinations) {
  const form = node('form', 'project-form');
  const destination = node('select');
  destination.append(...destinations.map(db => new Option(db.name, db.name)));
  if (destinations.some(db => db.name === activity.database)) destination.value = activity.database;
  const submit = node('button', 'primary-button', 'Copy');
  submit.type = 'submit';
  form.append(settingsField('Destination database', destination), submit,
    button('Cancel', () => form.closest('.activity-editor').remove()));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      const copy = await request('activity/manage', { ...projectContext(activity), operation: 'copy', id: activity.id, destination: destination.value });
      showMessage('Activity copied.');
      openActivity(copy.id);
    } catch (error) { showMessage(error.message, true); }
    finally { submit.disabled = false; }
  });
  return panel('Copy Activity', form);
}

async function removeActivity(activity) {
  const context = { ...projectContext(activity), id: activity.id };
  try {
    const impact = await request('activity/manage', { ...context, operation: 'delete-review' });
    const affected = [`Delete “${activity.referenceProduct || activity.name}” from ${activity.database}?`];
    if (activity.consumerCount) affected.push(`This Activity has ${activity.consumerCount} consumers.`);
    if (impact.products.length) affected.push(`Its products and wastes will also be removed: ${impact.products.join(', ')}.`);
    if (impact.methods) affected.push(`Characterization factors will be removed from ${impact.methods} impact categories.`);
    if (!window.confirm(affected.join('\n'))) return;
    const result = await request('activity/manage', { ...context, operation: 'delete', confirmed: true });
    for (const id of result.ids) forgetOpenView('Activity', id);
    showMessage('Activity deleted.');
    openDatabase(activity.database);
  } catch (error) { showMessage(error.message, true); }
}

function safeFilename(name) {
  return name.replace(/[^\p{L}\p{N}_-]+/gu, '-') || 'activity-hub';
}

function downloadBlob(filename, data) {
  const url = URL.createObjectURL(data);
  const link = node('a');
  link.href = url;
  link.download = filename;
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function download(filename, contents, type) {
  downloadBlob(filename, new Blob([contents], { type }));
}

function plotExports(filename, plot, rules = '', label = 'Download', { background = false, copyLabel = 'Copy plot image', captions = [] } = {}) {
  const captionHeight = captions.length ? captions.length * 22 + 12 : 0;
  const dimensions = () => ({
    width: Math.max(plot.viewBox.baseVal.width, ...captions.map(line => line.length * 8 + 32)),
    height: plot.viewBox.baseVal.height + captionHeight,
  });
  if (captionHeight) {
    const describeExport = () => {
      const { width, height } = dimensions();
      plot.dataset.exportWidth = width;
      plot.dataset.exportHeight = height;
    };
    describeExport();
    plot.addEventListener('plot-resized', describeExport);
  }
  const graphic = (withBackground = background) => {
    const viewBox = plot.viewBox.baseVal;
    const { width, height } = dimensions();
    const exported = plot.cloneNode(true);
    exported.setAttribute('width', width);
    exported.setAttribute('height', height);
    exported.setAttribute('viewBox', `${viewBox.x} ${viewBox.y - captionHeight} ${width} ${height}`);
    captions.forEach((line, index) => {
      exported.append(svgNode('text', { x: viewBox.x + 12, y: viewBox.y - captionHeight + (index + 1) * 22,
        fill: 'var(--ink)' }, line));
    });
    const style = getComputedStyle(root);
    const colors = ['surface', 'edge', 'positive-bar', 'negative-bar', 'ink', 'muted', 'active', 'accent',
      'traversal-path-impact', 'traversal-path-benefit', 'traversal-direct-impact', 'traversal-direct-benefit',
      'traversal-category-lightness'];
    colors.push(...(preferences.plotColors || []).map((_, index) => `plot-series-${index}`));
    const tokens = colors.map(key => `--${key}:${style.getPropertyValue(`--${key}`)}`).join(';');
    if (withBackground) {
      exported.prepend(svgNode('rect', { x: viewBox.x, y: viewBox.y - captionHeight, width, height,
        fill: 'var(--surface)' }));
    }
    exported.prepend(svgNode('style', {}, `svg {${tokens};font:13px system-ui,sans-serif} ${rules}`));
    return new Blob([new XMLSerializer().serializeToString(exported)], { type: 'image/svg+xml' });
  };
  const png = async (withBackground = background) => {
    const { width, height } = dimensions();
    const url = URL.createObjectURL(graphic(withBackground));
    try {
      const image = new Image();
      image.src = url;
      await image.decode();
      const scale = Math.min(2, 8192 / Math.max(width, height), Math.sqrt(16_000_000 / (width * height)));
      const canvas = node('canvas');
      canvas.width = Math.ceil(width * scale);
      canvas.height = Math.ceil(height * scale);
      canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
      if (!blob) throw new Error('The plot could not be exported as PNG.');
      return blob;
    } finally { URL.revokeObjectURL(url); }
  };
  const svg = button(`${label} SVG`, () => downloadBlob(`${filename}.svg`, graphic()));
  const raster = button(`${label} PNG`, async () => {
    try { downloadBlob(`${filename}.png`, await png()); }
    catch (error) { showMessage(error.message, true); }
  });
  const copy = button(copyLabel, async () => {
    try {
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': png(true) })]);
      showMessage(copyLabel === 'Copy graph image' ? 'Graph image copied.' : 'Plot image copied.');
    } catch (error) { showMessage(error.message, true); }
  });
  return actionGroup(label === 'Download graph' ? 'Export graph' : 'Export plot', [svg, raster, copy]);
}

function copyText(text) {
  // Safari requires the clipboard write to begin during the click.
  const plainText = text.then(value => new Blob([value], { type: 'text/plain' }));
  return navigator.clipboard.write([new ClipboardItem({ 'text/plain': plainText })]);
}

function resultCellClipboardText(rows) {
  return rows.map(row => row.map(value => {
    const text = Object.is(value, -0) ? '-0' : String(value ?? '');
    return /["\t\r\n]/.test(text) || (row.length === 1 && text === '')
      ? '"' + text.replaceAll('"', '""') + '"' : text;
  }).join('\t')).join('\n') + '\n';
}

function selectableResultTable(scroll, headers, values, {
  offset = 0, total = values.length, selection = {}, key = '', allRows = () => values,
} = {}) {
  const body = scroll.querySelector('tbody');
  const rows = Array.from(body.rows, row => Array.from(row.cells));
  if (!rows.length || !headers.length) return scroll;
  const cellAt = target => {
    const cell = target.closest('td');
    return cell?.parentElement.parentElement === body ? cell : null;
  };
  const width = headers.length;
  const coordinates = cell => [offset + cell.parentElement.sectionRowIndex, cell.cellIndex];
  const position = cell => {
    const [row, column] = coordinates(cell);
    return row * width + column;
  };
  if (selection.key !== key) Object.assign(selection, { key, cells: new Set(), all: false, anchor: null });
  const cells = rows.flat();
  let active = cells[0];
  selection.anchor ??= coordinates(active);
  let drag;
  active.tabIndex = 0;
  scroll.classList.add('result-cell-selection');

  const status = node('span', 'muted');
  status.setAttribute('role', 'status');
  const count = () => selection.all ? total * width - selection.cells.size : selection.cells.size;
  const selectedPosition = index => selection.all !== selection.cells.has(index);
  const copyRecords = async withHeadings => {
    const positions = [...selection.cells];
    const rowOf = index => Math.floor(index / width);
    const columnOf = index => index % width;
    const rowIndices = selection.all ? Array.from({ length: total }, (_, row) => row)
      .filter(row => headers.some((_, column) => selectedPosition(row * width + column)))
      : [...new Set(positions.map(rowOf))];
    const columns = selection.all ? headers.map((_, column) => column)
      .filter(column => rowIndices.some(row => selectedPosition(row * width + column)))
      : [...new Set(positions.map(columnOf))];
    const local = rowIndices.every(row => row >= offset && row < offset + values.length);
    const data = local ? values : await allRows();
    const records = rowIndices.map(row => columns.map(column => data[local ? row - offset : row][column]));
    if (withHeadings) records.unshift(columns.map(column => headers[column]));
    return resultCellClipboardText(records);
  };
  const copy = async withHeadings => {
    if (!count()) return;
    try {
      await copyText(copyRecords(withHeadings));
      showMessage('Selected Results cells copied.');
    } catch (error) { showMessage(error.message, true); }
  };
  const copyCells = button('Copy selected cells', () => copy(false));
  const copyHeadings = button('Copy selected cells with headings', () => copy(true));
  const actions = node('div', 'graph-controls result-cell-actions', copyCells);
  actions.append(copyHeadings, status);

  const update = () => {
    for (const cell of cells) {
      const selected = selectedPosition(position(cell));
      cell.toggleAttribute('data-selected', selected);
      if (selected) cell.setAttribute('aria-description', 'Selected');
      else cell.removeAttribute('aria-description');
    }
    const amount = count();
    copyCells.disabled = copyHeadings.disabled = !amount;
    actions.hidden = !amount;
    status.textContent = amount ? amount + (amount === 1 ? ' cell selected' : ' cells selected') : '';
  };
  update();

  const reset = (all = false, exceptions = new Set()) => {
    selection.all = all;
    selection.cells = exceptions;
  };
  const addRange = ([y1, x1], [y2, x2]) => {
    for (let row = Math.min(y1, y2); row <= Math.max(y1, y2); row++) {
      for (let column = Math.min(x1, x2); column <= Math.max(x1, x2); column++) {
        const index = row * width + column;
        if (selection.all) selection.cells.delete(index);
        else selection.cells.add(index);
      }
    }
  };
  const focus = (cell, reveal = false) => {
    active.tabIndex = -1;
    active = cell;
    active.tabIndex = 0;
    cell.focus({ preventScroll: true });
    if (reveal) cell.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  };
  const select = (cell, extend, additive) => {
    const point = coordinates(cell);
    if (!additive) reset();
    if (extend) addRange(selection.anchor, point);
    else {
      selection.anchor = point;
      const index = position(cell);
      if (!selection.cells.delete(index)) selection.cells.add(index);
    }
    update();
  };

  scroll.addEventListener('focusin', event => {
    if (event.target === active && !count() && !drag) select(active, false, false);
  });
  scroll.addEventListener('pointerdown', event => {
    drag = null;
    const cell = cellAt(event.target);
    if (!cell || !event.isPrimary || event.button !== 0 || event.altKey || event.pointerType === 'touch') return;
    const additive = event.ctrlKey || event.metaKey;
    const link = event.target.closest('button, a');
    drag = { origin: event.shiftKey ? selection.anchor : coordinates(cell), cell, moved: false,
      all: additive && selection.all, base: additive ? new Set(selection.cells) : new Set() };
    if (link && !additive && !event.shiftKey) return;
    event.preventDefault();
    select(cell, event.shiftKey, additive);
    focus(cell);
  });
  scroll.addEventListener('pointermove', event => {
    if (!drag || !(event.buttons & 1)) return;
    const cell = cellAt(event.target);
    if (!cell || cell === drag.cell) return;
    drag.cell = cell;
    drag.moved = true;
    selection.anchor = drag.origin;
    reset(drag.all, new Set(drag.base));
    addRange(selection.anchor, coordinates(cell));
    update();
    focus(cell);
  });
  scroll.addEventListener('click', event => {
    const cell = cellAt(event.target);
    if (event.detail && (drag?.moved || (cell && !event.altKey &&
        (event.ctrlKey || event.metaKey || event.shiftKey) && event.target.closest('button, a')))) {
      event.preventDefault();
      event.stopPropagation();
    } else if (cell && event.pointerType === 'touch' && !event.target.closest('button, a')) {
      select(cell, false, false);
      focus(cell);
    }
    drag = null;
  }, true);
  scroll.addEventListener('keydown', event => {
    const cell = cellAt(event.target);
    if (!cell || event.altKey || event.defaultPrevented) return;
    const primary = event.ctrlKey || event.metaKey;
    const key = event.key.toLowerCase();
    if (primary && key === 'c' && count() && window.getSelection()?.isCollapsed !== false) {
      event.preventDefault();
      copy(event.shiftKey);
    } else if (primary && key === 'a' && !event.shiftKey) {
      event.preventDefault();
      reset(true);
      update();
    } else if (primary && key === ' ') {
      event.preventDefault();
      select(cell, false, true);
    } else if (key === 'escape' && count()) {
      event.preventDefault();
      selection.anchor = coordinates(cell);
      reset();
      update();
    } else {
      let row = cell.parentElement.sectionRowIndex;
      let column = cell.cellIndex;
      const steps = { arrowup: [-1, 0], arrowdown: [1, 0], arrowleft: [0, -1], arrowright: [0, 1] };
      if (Object.hasOwn(steps, key)) {
        const [dy, dx] = steps[key];
        row = Math.max(0, Math.min(rows.length - 1, row + dy * (primary ? rows.length : 1)));
        column = Math.max(0, Math.min(headers.length - 1, column + dx * (primary ? headers.length : 1)));
      } else if (key === 'home' || key === 'end') {
        column = key === 'home' ? 0 : headers.length - 1;
        if (primary) row = key === 'home' ? 0 : rows.length - 1;
      } else return;
      event.preventDefault();
      const next = rows[row][column];
      select(next, event.shiftKey, false);
      focus(next, true);
    }
  });
  const result = node('div', '', actions);
  result.append(scroll);
  return result;
}

const resultSections = new Map([
  ['inventory', ['Inventory', () => openDetailedResults('inventory', 'Inventory')]],
  ['scores', ['LCA scores', () => navigate('results')]],
  ['elementary', ['Elementary flow contributions', () => openDetailedResults('elementary', 'Elementary flow contributions')]],
  ['process', ['Process contributions', () => openDetailedResults('process', 'Process contributions')]],
  ['tree', ['Contribution Tree', () => openTraversal('tree')]],
  ['sankey', ['Sankey', () => openTraversal('sankey')]],
  ['monte-carlo', ['Monte Carlo', () => openMonteCarlo()]],
  ['sensitivity', ['Sensitivity Analysis', () => openSensitivity()]],
]);

function releaseResultTabLayout() {
  resultTabLayout?.observer.disconnect();
  resultTabLayout = undefined;
}

function resultNavigation(active) {
  const source = calculation;
  const navigation = node('nav', 'result-navigation');
  navigation.setAttribute('aria-label', 'Calculation result views');
  let current;
  for (const id of source.resultOrder || resultSections.keys()) {
    const [label, action] = resultSections.get(id);
    const link = button(label, event => {
      source.focusResultTab = event.detail === 0 ? id : undefined;
      action();
    });
    if (label === active) {
      link.setAttribute('aria-current', 'page');
      current = link;
    }
    makeViewMovable(link, link, id);
    navigation.append(link);
  }
  enableViewReordering(navigation, order => { source.resultOrder = order; });
  const strip = node('div', 'result-tabs', navigation);
  const scrollTabs = (event, direction) => {
    if (event.currentTarget.getAttribute('aria-disabled') !== 'true') {
      navigation.scrollBy(direction * navigation.clientWidth * .65, 0);
    }
  };
  const previous = button('‹', event => scrollTabs(event, -1));
  const next = button('›', event => scrollTabs(event, 1));
  previous.setAttribute('aria-label', 'Scroll Results views left');
  next.setAttribute('aria-label', 'Scroll Results views right');
  const controls = node('div', 'result-tab-scroll', previous);
  controls.append(next);
  controls.hidden = true;
  strip.append(controls);
  const updateScroll = () => {
    const fits = navigation.scrollWidth <= strip.clientWidth;
    if (fits && controls.contains(document.activeElement)) current?.focus({ preventScroll: true });
    controls.hidden = fits;
    previous.setAttribute('aria-disabled', String(navigation.scrollLeft < 1));
    next.setAttribute('aria-disabled', String(navigation.scrollLeft >= navigation.scrollWidth - navigation.clientWidth - 1));
  };
  const revealCurrent = () => {
    if (!strip.isConnected || !current) return;
    updateScroll();
    revealOpenView(navigation, current);
    updateScroll();
    if (source.focusResultTab === current.dataset.movableView) {
      source.focusResultTab = undefined;
      current.focus({ preventScroll: true });
    }
  };
  navigation.addEventListener('scroll', updateScroll, { passive: true });
  navigation.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.shiftKey || event.metaKey) return;
    const tabs = [...navigation.children];
    const index = tabs.indexOf(event.target);
    if (index < 0) return;
    const positions = { Home: 0, End: tabs.length - 1,
      ArrowLeft: (index + tabs.length - 1) % tabs.length, ArrowRight: (index + 1) % tabs.length };
    if (!Object.hasOwn(positions, event.key)) return;
    event.preventDefault();
    const tab = tabs[positions[event.key]];
    tab.focus({ preventScroll: true });
    revealOpenView(navigation, tab);
  });
  releaseResultTabLayout();
  const observer = new ResizeObserver(revealCurrent);
  resultTabLayout = { strip, observer };
  observer.observe(strip);
  return strip;
}

function resultView() {
  if (!calculation) return [heading('LCA Results'), node('p', 'muted', 'Run a calculation setup to see results.')];
  const source = calculation;
  rememberResultView('scores', () => navigate('results'));
  const panels = retainedResultPanels('scores', () => {
    const preview = node('div');
    let previewCase = source.selectedScore;
    const drawPreview = () => {
      preview.replaceChildren(contributionPanel(source, previewCase, index => {
        previewCase = index;
        drawPreview();
        preview.querySelector('select').focus();
      }));
    };
    drawPreview();
    return [scoreOverviewPanel(), preview];
  });
  return [heading(source.setup, 'LCA Results'), resultNavigation('LCA scores'), ...panels];
}

function retainedResultPanels(section, create) {
  let panels = resultPanels.get(calculation);
  if (!panels) {
    panels = new Map();
    resultPanels.set(calculation, panels);
  }
  if (!panels.has(section)) panels.set(section, create());
  return panels.get(section);
}

function rememberResultView(section, open) {
  const source = calculation;
  source.section = section;
  writeResultAddress(source);
  const label = source.runNumber > 1 ? `${source.setup} (${source.runNumber})` : source.setup;
  rememberOpenView('Results', source.job, label, () => {
    calculation = source;
    open();
  }, 'setups');
}

function writeResultAddress(source) {
  const params = new URLSearchParams({ result: source.job, section: source.section,
    project: project.project, case: source.selectedScore });
  if (source.section === 'sensitivity' && source.analysisAddress?.case === source.selectedScore) {
    params.set('analysis', source.analysisAddress.id);
  }
  history.replaceState(null, '', `?${params}`);
}

function validResultCase(source, value) {
  if (value == null || value === '') return false;
  if (typeof value === 'string' && !/^\d+$/.test(value)) return false;
  const index = Number(value);
  return Number.isSafeInteger(index) && index >= 0 && index < source.scores.length;
}

function setResultCase(source, value, historyIndex) {
  if (!validResultCase(source, value)) return false;
  const index = Number(value);
  const cases = source.caseHistory;
  if (historyIndex !== undefined) cases.index = historyIndex;
  else if (cases.values[cases.index] !== index) {
    cases.values.splice(++cases.index, cases.values.length, index);
  }
  source.selectedScore = index;
  sessionStorage.setItem(`result-case:${source.job}`, index);
  if (calculation === source && currentView === 'results' && source.section) writeResultAddress(source);
  return true;
}

function resultCaseLabel(score) {
  return [`Reference ${score.referenceIndex + 1}: ${score.referenceFlow}`, score.category, score.scenario].filter(Boolean).join(' · ');
}

function resultCaseContext(source, index = source.selectedScore) {
  const row = source.scores[index];
  const score = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 8 }).format(row.score);
  return `${source.setup} · Run ${source.job.slice(0, 8)} · ${resultCaseLabel(row)} · Score ${score} ${row.unit}`;
}

function resultCaseControls(source, onChange) {
  const select = node('select');
  select.append(...source.scores.map((row, index) => new Option(resultCaseLabel(row), index)));
  const context = node('output', 'result-case-context');
  context.setAttribute('aria-live', 'polite');
  const update = () => {
    select.value = String(source.selectedScore);
    previous.disabled = source.caseHistory.index === 0;
    next.disabled = source.caseHistory.index === source.caseHistory.values.length - 1;
    context.textContent = resultCaseContext(source);
  };
  const change = (index, position, focus) => {
    if (!setResultCase(source, index, position)) return;
    update();
    onChange(focus);
  };
  const step = offset => {
    const position = source.caseHistory.index + offset;
    change(source.caseHistory.values[position], position, offset < 0 ? 'previous' : 'next');
  };
  const previous = button('Previous result case', () => step(-1));
  const next = button('Next result case', () => step(1));
  select.addEventListener('change', () => change(select.value, undefined, 'select'));
  for (const [control, focus] of [[select, 'select'], [previous, 'previous'], [next, 'next']]) control.dataset.caseControl = focus;
  const controls = node('div', 'result-case-controls');
  controls.append(settingsField('Reference flow, category and scenario', select), previous, next, context);
  update();
  return { controls, update };
}

function restoreResultCaseFocus(focus) {
  const control = view.querySelector(`[data-case-control="${focus}"]:not(:disabled)`) ||
    view.querySelector('[data-case-control="select"]');
  control?.focus({ preventScroll: true });
}

function resultSelection(source, index = source.selectedScore) {
  if (!source.selections.has(index)) source.selections.set(index, { treeVisits: new Map() });
  return source.selections.get(index);
}

function resultHandoff(source, label, matches = () => true, open = index => {
  setResultCase(source, index);
  openDetailedResults('process', 'Process contributions', true);
}) {
  const select = node('select');
  const action = button('Open this result', () => open(Number(select.value)));
  const refresh = () => {
    const previous = select.value;
    const options = source.scores.flatMap((score, index) => matches(score) ? [new Option(resultCaseLabel(score), index)] : []);
    select.replaceChildren(new Option('Choose an exact result', ''), ...options);
    if (options.some(option => option.value === previous)) select.value = previous;
    action.disabled = select.value === '';
  };
  select.addEventListener('change', () => { action.disabled = select.value === ''; });
  const controls = node('div', 'result-handoff');
  controls.append(settingsField(label, select), action);
  refresh();
  return { controls, refresh };
}

function openDetailedResults(kind, title, inspect = false) {
  ++viewSequence;
  currentView = 'results';
  markNavigation('results');
  rememberResultView(kind, () => openDetailedResults(kind, title));
  const [titleBar, detail, prepare, alternate] = retainedResultPanels(kind, () => {
    const source = calculation;
    const inventory = kind === 'inventory';
    const titleBar = heading(title, source.setup);
    const body = node('div');
    const detail = inventory ? inventoryPanel() : node('div');
    const alternate = node('div');
    alternate.hidden = true;
    const cases = inventory ? null : resultCaseControls(source, () => prepare());
    if (!inventory) detail.append(cases.controls, body);
    function prepare(showDetail) {
      if (inventory) return;
      if (showDetail && detail.hidden) chooser.click();
      cases.update();
      const [result] = retainedResultPanels(`${kind}:${source.selectedScore}`, () =>
        [detailedResultsPanel(kind, title, source, source.selectedScore)]);
      if (body.firstChild !== result) body.replaceChildren(result);
      result.dispatchEvent(new Event('result-selection'));
    }
    const alternateLabel = inventory ? 'Inspect one reference flow' : 'Compare contributions';
    const chooser = button(alternateLabel, () => {
      if (!alternate.firstChild) {
        alternate.append(inventory ? detailedResultsPanel(kind, 'One reference flow', source) : comparisonPanel(kind, title, source));
      }
      detail.hidden = !detail.hidden;
      alternate.hidden = !detail.hidden;
      chooser.textContent = detail.hidden ? (inventory ? 'Compare all reference flows' : 'Inspect one result') : alternateLabel;
    });
    titleBar.append(chooser);
    return [titleBar, detail, prepare, alternate];
  });
  prepare(inspect);
  view.replaceChildren(titleBar, resultNavigation(title), detail, alternate);
  view.setAttribute('aria-busy', 'false');
}

function scoreOverviewPanel() {
  const source = calculation;
  const controls = node('div', 'project-form score-comparison-controls');
  const compare = node('select');
  const methods = node('select');
  const scenarios = node('select');
  const display = node('select');
  display.append(new Option('Plot', 'plot'), new Option('Table', 'table'));
  const values = node('select');
  values.append(new Option('Absolute', 'absolute'), new Option('Relative', 'relative'));
  const [flipLabel, flip] = settingCheckbox('Flip groups', false);
  const [horizontalLabel, horizontal] = settingCheckbox('Horizontal bars', false);
  const [fullLabel, full] = settingCheckbox('Full labels', false);
  const categoryLabel = settingsField('Impact category', methods);
  const scenarioLabel = settingsField('Scenario', scenarios);
  for (const [index, row] of new Map(source.scores.map(row => [row.categoryIndex, row]))) {
    methods.append(new Option(row.category, index));
  }
  const scenarioNames = [...new Set(source.scores.map(row => row.scenario).filter(name => name !== undefined))];
  scenarios.append(...scenarioNames.map((name, index) => new Option(name, index)));
  const handoff = resultHandoff(source, 'Score to open', row =>
    (categoryLabel.hidden || row.categoryIndex === Number(methods.value)) &&
    (scenarioLabel.hidden || row.scenario === scenarioNames[Number(scenarios.value)]));
  const presentation = optionDisclosure('Display options',
    node('div', 'result-option-fields', settingsField('Values', values)));
  presentation.lastElementChild.append(settingsField('Display', display), flipLabel, horizontalLabel, fullLabel);
  controls.append(settingsField('Compare', compare), categoryLabel, scenarioLabel, presentation);
  const contents = node('div');
  const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 8 });
  const downloadAll = button('Download CSV', () => {
    download(`${safeFilename(source.setup)}-scores.csv`, source.csv, 'text/csv;charset=utf-8');
  });
  let sequence = 0;
  const render = async () => {
    const current = ++sequence;
    const query = new URLSearchParams({ id: source.job, compare: compare.value || 'reference_flows',
      method: methods.value || 0, scenario: scenarios.value || 0, relative: values.value === 'relative', flipped: flip.checked });
    contents.setAttribute('aria-busy', 'true');
    contents.replaceChildren();
    try {
      const data = await request(`results/scores?${query}`);
      if (sequence !== current) return;
      if (compare.options.length === 0) {
        compare.append(...data.modes.map(mode => new Option(mode.label, mode.value)));
      }
      const mode = compare.value;
      categoryLabel.hidden = !['reference_flows', 'flows_x_scenarios'].includes(mode);
      scenarioLabel.hidden = !scenarioNames.length || !['reference_flows', 'flows_x_methods'].includes(mode);
      flipLabel.hidden = mode === 'reference_flows';
      horizontalLabel.hidden = fullLabel.hidden = display.value !== 'plot';
      describeOptions(presentation, [display.selectedOptions[0].text, values.selectedOptions[0].text,
        !flipLabel.hidden && flip.checked && 'Flipped groups',
        !horizontalLabel.hidden && horizontal.checked && 'Horizontal bars',
        !fullLabel.hidden && full.checked && 'Full labels'].filter(Boolean).join(' · '));
      handoff.refresh();
      const exportActions = [];
      const filename = safeFilename(data.filename);
      const comparisonFile = async extension => {
        const response = await fetch(`/api/results/scores/${extension}?${query}`, { headers: { Authorization: `Bearer ${token}` } });
        if (!response.ok) await readResponse(response);
        return response;
      };
      for (const [name, extension] of [['CSV', 'csv'], ['Excel', 'xlsx']]) {
        exportActions.push(button(`Download comparison ${name}`, async () => {
          try { downloadBlob(`${filename}.${extension}`, await (await comparisonFile(extension)).blob()); }
          catch (error) { showMessage(error.message, true); }
        }));
      }
      exportActions.push(button('Copy comparison table', async () => {
        try {
          await copyText(comparisonFile('tsv').then(response => response.text()));
          showMessage('Score comparison copied.');
        } catch (error) { showMessage(error.message, true); }
      }));
      contents.append(node('div', 'graph-controls score-comparison-actions',
        actionGroup('Export comparison', exportActions)));
      if (display.value === 'plot') {
        data.panels.forEach((plot, index) => {
          const chart = scoreChart(plot, horizontal.checked, full.checked, values.value === 'relative');
          const suffix = plot.title ? `-${index + 1}` : '';
          contents.append(panel(plot.title || 'Score plot', chart, plotExports(filename + suffix, chart.firstElementChild)));
        });
      } else {
        const formatted = data.rows.map(row => row.map(value => typeof value === 'number' ? number.format(value) : value));
        const comparison = table(data.headers, formatted);
        comparison.classList.add('score-comparison-table');
        comparison.tabIndex = 0;
        comparison.setAttribute('role', 'region');
        comparison.setAttribute('aria-label', 'LCA score comparison table');
        comparison.addEventListener('keydown', event => {
          if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
          const step = event.key === 'ArrowLeft' ? -48 : event.key === 'ArrowRight' ? 48 : 0;
          if (!step || comparison.scrollWidth <= comparison.clientWidth) return;
          event.preventDefault();
          comparison.scrollLeft += step;
        });
        for (const row of comparison.querySelectorAll('tr')) {
          for (const [index, cell] of Array.from(row.cells).entries()) {
            if (['absolute', 'relative', 'amount'].includes(data.headers[index])) cell.classList.add('numeric', 'nowrap');
          }
        }
        contents.append(selectableResultTable(comparison, data.headers, data.rows));
      }
    } catch (error) {
      if (sequence !== current) return;
      if (contents.isConnected) showMessage(error.message, true);
      contents.append(node('p', 'empty', error.message));
    }
    finally { if (sequence === current) contents.setAttribute('aria-busy', 'false'); }
  };
  controls.addEventListener('change', render);
  queueMicrotask(render);
  const section = panel('LCA scores', [controls, handoff.controls, contents], actionGroup('Export scores', [downloadAll]));
  section.classList.add('score-overview');
  return section;
}

function scoreChart(plot, horizontal, full, relative) {
  const { groups, series, values, unit, errors } = plot;
  const longestLabel = items => items.reduce((length, item) => Math.max(length, item.length), 0);
  const labelLength = full ? longestLabel(groups) : Math.min(longestLabel(groups), 26);
  const legendWidth = full ? longestLabel(series) * 7 + 28 : 205;
  const legendHeight = Math.ceil(series.length / 4) * 18 + 16;
  const barCount = plot.stacked ? 1 : series.length;
  const plotHeight = horizontal ? Math.max(150, groups.length * (barCount * 15 + 15)) : 206;
  const tall = plotHeight + 99 + legendHeight;
  const minimumWidth = !horizontal && groups.length === 1 && series.length === 1
    ? Math.max(350, Math.min(700, view.clientWidth - 26)) : 700;
  const wide = Math.max(minimumWidth, legendWidth * Math.min(series.length, 4) + 20, horizontal ? 850 :
    groups.length * Math.max(98, (full ? labelLength * 7 : 184) + 8, barCount * 17) + 65);
  const labelWidth = horizontal ? labelLength * 7 + 28 : 52;
  const chart = svgNode('svg', { viewBox: `0 0 ${wide} ${tall}`, width: wide, height: tall,
    role: 'img', 'aria-label': plot.title || 'LCA score comparison', 'font-family': 'system-ui, sans-serif', 'font-size': 12 });
  const extents = plot.stacked ? values.flatMap(row => [
    row.reduce((sum, value) => sum + Math.min(value, 0), 0), row.reduce((sum, value) => sum + Math.max(value, 0), 0),
  ]) : values.flat();
  errors?.forEach((row, index) => row.forEach((error, column) => {
    if (error == null) return;
    const value = values[index][column];
    extents.push(value - error, value + error);
  }));
  const range = extents.reduce(([low, high], value) => [Math.min(low, value), Math.max(high, value)], [0, 0]);
  const [min, max] = range;
  const x = value => labelWidth + (value - min) / (max - min || 1) * (wide - labelWidth - 22);
  const y = value => plotHeight + 38 - (value - min) / (max - min || 1) * plotHeight;
  const text = 'var(--ink)';
  const grid = 'var(--edge)';
  const label = (value, limit = 26) => full || value.length <= limit ? value : `${value.slice(0, limit - 1)}…`;
  const palette = series.map((_, index) => plotSeriesColor(index));
  chart.append(svgNode('rect', { width: wide, height: tall, fill: 'var(--surface)' }));
  const span = max - min || 1;
  const ticks = [0];
  for (const end of [min, max]) {
    if (Math.abs(end) < span * 0.1) continue;
    ticks.push(end);
    if (Math.abs(end) >= span * 0.36) ticks.push(end / 2);
  }
  const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 3 });
  for (const value of ticks) {
    const axis = horizontal
      ? { x1: x(value), x2: x(value), y1: 26, y2: plotHeight + 32 }
      : { x1: labelWidth, x2: wide - 20, y1: y(value), y2: y(value) };
    const tick = horizontal
      ? { x: x(value), y: plotHeight + 50, 'text-anchor': 'middle' }
      : { x: labelWidth - 7, y: y(value) + 4, 'text-anchor': 'end' };
    chart.append(svgNode('line', { ...axis, stroke: grid }), svgNode('text', { ...tick, fill: text }, number.format(value)));
  }
  chart.append(svgNode('text', { x: 16, y: 18, fill: text }, unit));
  const step = horizontal ? plotHeight / groups.length : (wide - labelWidth - 22) / groups.length;
  const groupWidth = Math.min(step - 13, (plot.stacked ? 85 : 46 * barCount));
  const barWidth = groupWidth / barCount;
  groups.forEach((group, index) => {
    const start = (horizontal ? 32 : labelWidth) + step * index;
    const position = horizontal
      ? { x: labelWidth - 8, y: start + step / 2, 'text-anchor': 'end' }
      : { x: start + step / 2, y: plotHeight + 57, 'text-anchor': 'middle' };
    const groupLimit = !horizontal && groups.length === 1 ? Math.floor((wide - 80) / 7) : 26;
    const caption = svgNode('text', { ...position, fill: text }, label(group, groupLimit));
    caption.append(svgNode('title', {}, group));
    chart.append(caption);
    let positive = 0;
    let negative = 0;
    values[index].forEach((value, column) => {
      const error = errors?.[index][column];
      if (value === 0 && error == null) return;
      const offset = start + (step - groupWidth) / 2 + (plot.stacked ? 0 : column * barWidth);
      const base = plot.stacked ? (value >= 0 ? positive : negative) : 0;
      const end = base + value;
      if (value >= 0) positive += value;
      else negative += value;
      const bounds = horizontal
        ? { x: Math.min(x(base), x(end)), y: offset, width: Math.abs(x(end) - x(base)), height: barWidth - 2 }
        : { x: offset, y: Math.min(y(base), y(end)), width: barWidth - 2, height: Math.abs(y(end) - y(base)) };
      const bar = svgNode('rect', { ...bounds, fill: palette[column] });
      const cellUnit = relative ? '%' : plot.groupUnits[group] || plot.seriesUnits[series[column]] || unit;
      if (error == null) {
        bar.append(svgNode('title', {}, `${group} · ${series[column]} · ${value} ${cellUnit}`));
        chart.append(bar);
      } else {
        const center = offset + (barWidth - 2) / 2;
        const scale = horizontal ? x : y;
        const lower = scale(value - error);
        const upper = scale(value + error);
        const interval = horizontal
          ? `M${lower},${center}H${upper} M${lower},${center - 4}v8 M${upper},${center - 4}v8`
          : `M${center},${lower}V${upper} M${center - 4},${lower}h8 M${center - 4},${upper}h8`;
        const title = `${group} · ${series[column]} · δ = ${value} ± ${error}`;
        const point = svgNode('g', { role: 'img', 'aria-label': title });
        point.append(svgNode('title', {}, title), bar,
          svgNode('path', { d: interval, stroke: text, 'stroke-width': 1.5, fill: 'none' }));
        chart.append(point);
      }
    });
    if (plot.stacked && positive && negative) {
      const total = positive + negative;
      const middle = start + step / 2;
      const dot = svgNode('circle', { cx: horizontal ? x(total) : middle, cy: horizontal ? middle : y(total), r: 4, fill: text });
      dot.append(svgNode('title', {}, `Net score · ${number.format(total)}`));
      chart.append(dot);
    }
  });
  series.forEach((name, index) => {
    const xPos = 19 + index % 4 * (wide - 30) / 4;
    const yPos = plotHeight + 86 + 18 * Math.floor(index / 4);
    chart.append(svgNode('rect', { x: xPos, y: yPos - 8, width: 9, height: 9, fill: palette[index] }));
    const seriesLimit = series.length === 1 ? Math.floor((wide - 48) / 7) : 26;
    const legend = svgNode('text', { x: xPos + 14, y: yPos, fill: text }, label(name, seriesLimit));
    legend.append(svgNode('title', {}, name));
    chart.append(legend);
  });
  return node('div', 'graph-scroll', chart);
}

function comparisonPanel(kind, title, source) {
  const form = node('form', 'project-form');
  const setOptions = (choices, selected) => {
    const input = node('select');
    input.append(...choices.map(([value, label]) => new Option(label, value)));
    if (selected !== undefined) input.value = selected;
    return input;
  };
  const compare = setOptions([
    ['reference', 'Reference flows'], ['category', 'Impact categories'],
    ...(source.scores.some(row => row.scenario !== undefined) ? [['scenario', 'Scenarios']] : []),
  ]);
  const index = setOptions(source.scores.map((row, key) => [key,
    [row.referenceFlow, row.category, row.scenario].filter(Boolean).join(' · ')]), source.selectedScore);
  const fields = kind === 'elementary' ? ['Name', 'Categories', 'Type', 'Unit', 'Database']
    : ['Product', 'Name', 'Location', 'Unit', 'Database'];
  const group = setOptions(['None', ...fields].map(value => [value.toLowerCase(), value]));
  const values = setOptions([['absolute', 'Absolute'], ['relative', 'Relative']]);
  const basis = setOptions([['score', 'Score'], ['range', 'Range']]);
  const limitType = setOptions([['percent', 'Minimum share (%)'], ['cum_percent', 'Cumulative share (%)'], ['number', 'Number of contributors']]);
  const limit = node('input');
  limit.type = 'number';
  limit.min = '0.01';
  limit.step = 'any';
  limit.max = '100';
  limit.value = '5';
  limit.required = true;
  limitType.addEventListener('change', () => {
    const count = limitType.value === 'number';
    limit.min = count ? '1' : '0.01';
    limit.step = count ? '1' : 'any';
    limit.max = count ? '' : '100';
    limit.value = count ? '10' : limitType.value === 'cum_percent' ? '95' : '5';
  });
  const display = setOptions([['plot', 'Plot'], ['table', 'Table']]);
  const [horizontalLabel, horizontal] = settingCheckbox('Horizontal bars', false);
  const [fullLabel, full] = settingCheckbox('Full labels', false);
  const submit = node('button', 'primary-button', 'Apply comparison');
  submit.type = 'submit';
  form.append(settingsField('Compare', compare), settingsField('Reference flow, category and scenario', index),
    settingsField('Group by', group), settingsField('Values', values), settingsField('Basis', basis),
    settingsField('Cutoff mode', limitType), settingsField('Cutoff', limit), settingsField('Display', display),
    horizontalLabel, fullLabel, submit);
  const output = node('div');
  let sequence = 0;
  const render = async () => {
    const current = ++sequence;
    const query = new URLSearchParams({ id: source.job, kind, compare: compare.value, case: index.value,
      group: group.value, values: values.value, basis: basis.value, limitType: limitType.value, limit: limit.value });
    const asTable = display.value === 'table';
    const horizontalBars = horizontal.checked;
    const fullLabels = full.checked;
    const relative = values.value === 'relative';
    output.setAttribute('aria-busy', 'true');
    try {
      const result = await request(`results/compare-contributions?${query}`);
      if (sequence !== current) return;
      const file = async format => {
        const response = await fetch(`/api/results/compare-contributions/${format}?${query}`,
          { headers: { Authorization: `Bearer ${token}` } });
        if (!response.ok) await readResponse(response);
        return response;
      };
      const filename = safeFilename(result.filename);
      const exportActions = [];
      for (const [format, label] of [['csv', 'CSV'], ['xlsx', 'Excel']]) {
        exportActions.push(button(`Download comparison ${label}`, async () => {
          try { downloadBlob(`${filename}.${format}`, await (await file(format)).blob()); }
          catch (error) { showMessage(error.message, true); }
        }));
      }
      exportActions.push(button('Copy comparison table', async () => {
        try {
          await copyText(file('tsv').then(response => response.text()));
          showMessage('Contribution comparison copied.');
        } catch (error) { showMessage(error.message, true); }
      }));
      const tools = node('div', 'graph-controls', actionGroup('Export comparison', exportActions));
      if (asTable) {
        const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 8 });
        const grid = table(result.headers, result.rows.map(row =>
          row.map(value => typeof value === 'number' ? number.format(value) : value)));
        output.replaceChildren(tools, selectableResultTable(grid, result.headers, result.rows));
      } else {
        const chart = scoreChart(result.plot, horizontalBars, fullLabels, relative);
        tools.append(plotExports(filename, chart.firstElementChild));
        output.replaceChildren(tools, chart);
      }
    } catch (error) {
      if (sequence !== current) return;
      if (output.isConnected) showMessage(error.message, true);
      if (!output.hasChildNodes()) output.append(node('p', 'empty', error.message));
    }
    finally { if (sequence === current) output.setAttribute('aria-busy', 'false'); }
  };
  form.addEventListener('submit', event => { event.preventDefault(); render(); });
  queueMicrotask(render);
  return panel(`Compare ${title.toLowerCase()}`, [form, output]);
}

function inventoryPanel() {
  const source = calculation;
  const form = node('form', 'project-form');
  const kind = workspaceChoices(form, 'Inventory type', [['biosphere', 'Biosphere flows'], ['technosphere', 'Technosphere flows']]);
  const names = [...new Set(source.scores.map(row => row.scenario).filter(Boolean))];
  const scenario = names.length ? workspaceChoices(form, 'Scenario', names, source.scores[source.selectedScore]?.scenario) : null;
  const handoff = resultHandoff(source, 'Reference flow and impact category to open',
    score => !scenario || score.scenario === scenario.value);
  const coverage = workspaceChoices(form, 'Characterization factors', [
    ['all', 'All flows'], ['with', 'With characterization factors'], ['without', 'Without characterization factors'],
  ]);
  const [zeroField, hideZeros] = settingCheckbox('Hide rows with only zeros', false);
  const search = node('input');
  search.type = 'search';
  const apply = node('button', 'primary-button', 'Apply filters');
  apply.type = 'submit';
  const inventoryOptions = optionDisclosure('Inventory filters', coverage.closest('label'), zeroField);
  form.append(settingsField('Filter inventory', search), apply, inventoryOptions);
  const advanced = node('details', 'inventory-column-options', node('summary', '', 'Column filters and sorting'));
  bindDisclosureEscape(advanced);
  advanced.hidden = true;
  const filters = node('div');
  const [multiSortField, multiSort] = settingCheckbox('Keep existing sort columns', false);
  const sortControls = node('div', 'inventory-sort-options', multiSortField);
  const columnsByType = new Map();
  const filtersByType = new Map();
  const sortByType = new Map();
  const cellSelection = {};
  advanced.append(filters, sortControls);
  const content = node('div');
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 8 });
  const selection = () => new URLSearchParams({ id: source.job, inventory: kind.value, scenario: scenario?.value || '',
    coverage: kind.value === 'biosphere' ? coverage.value : 'all', hideZeros: hideZeros.checked, q: search.value,
    columnFilters: JSON.stringify(filtersByType.get(kind.value) || {}), sort: JSON.stringify(sortByType.get(kind.value) || []),
  });
  let appliedQuery;
  const clearSort = button('Clear sorting', () => {
    if (appliedQuery?.get('inventory') !== kind.value) return;
    sortByType.delete(kind.value);
    const query = new URLSearchParams(appliedQuery);
    query.delete('sort');
    render(0, query);
  });
  sortControls.append(clearSort);
  let revision = 0;
  const render = async (offset = 0, query = selection(), focusColumn) => {
    const current = ++revision;
    content.setAttribute('aria-busy', 'true');
    try {
      const pageQuery = new URLSearchParams(query);
      pageQuery.set('offset', offset);
      const data = await request(`results/inventory?${pageQuery}`);
      if (current !== revision) return;
      appliedQuery = query;
      const appliedCoverage = query.get('coverage');
      describeOptions(inventoryOptions, [
        appliedCoverage !== 'all' && [...coverage.options].find(option => option.value === appliedCoverage)?.text,
        query.get('hideZeros') === 'true' && 'Zero rows hidden',
      ].filter(Boolean).join(' · '));
      const appliedFilters = Object.keys(JSON.parse(query.get('columnFilters') || '{}'));
      if (appliedFilters.length) describeOptions(advanced, `${appliedFilters.length} column ${appliedFilters.length === 1 ? 'filter' : 'filters'}`);
      else describeOptions(advanced, '');
      const inventory = query.get('inventory');
      const columns = data.headings.map((label, index) => ({
        label, key: data.fields[index] ?? `flow-${index - data.fields.length}`, numeric: index >= data.fields.length,
      }));
      if (!columnsByType.has(inventory)) {
        const editor = inventoryColumnControls(columns, settings => {
          filtersByType.set(inventory, settings);
          render();
        });
        columnsByType.set(inventory, editor);
      }
      const editor = columnsByType.get(inventory);
      if (editor.parentNode !== filters) filters.replaceChildren(editor);
      advanced.hidden = false;
      const values = data.rows.map(row => [...data.fields.map(field => row[field]), ...row.values]);
      const rows = values.map((row, index) => row.map((value, column) => {
        if (data.fields[column] === 'name') return button(value, () => openActivity(data.rows[index].id), 'text-button');
        return column >= data.fields.length ? format.format(value) : value;
      }));
      const grid = rows.length ? table(data.headings, rows) : node('p', 'empty', 'No inventory flows match these filters.');
      const sort = JSON.parse(query.get('sort') || '[]');
      clearSort.disabled = !sort.length;
      const headings = rows.length ? grid.querySelectorAll('th') : [];
      let focusTarget;
      if (rows.length) grid.classList.add('inventory-grid');
      for (const [index, cell] of headings.entries()) {
        const { key, label } = columns[index];
        const priority = sort.findIndex(item => item.column === key);
        const direction = sort[priority]?.direction;
        const order = button(label, event => {
          if (inventory !== kind.value) return;
          const previous = sortByType.get(inventory) || [];
          const next = event.shiftKey || multiSort.checked ? [...previous] : [];
          const position = next.findIndex(item => item.column === key);
          const current = previous.find(item => item.column === key);
          const updated = { column: key, direction: current?.direction === 'asc' ? 'desc' : 'asc' };
          if (position < 0) next.push(updated);
          else next[position] = updated;
          sortByType.set(inventory, next);
          const sorted = new URLSearchParams(query);
          sorted.set('sort', JSON.stringify(next));
          render(0, sorted, key);
        }, 'inventory-sort-heading');
        if (direction) {
          const symbol = node('span', '', `${direction === 'asc' ? '↑' : '↓'}${sort.length > 1 ? priority + 1 : ''}`);
          symbol.setAttribute('aria-hidden', 'true');
          order.append(symbol);
          order.setAttribute('aria-label', `${label}, ${direction === 'asc' ? 'ascending' : 'descending'}, sort priority ${priority + 1}`);
          if (priority === 0) cell.setAttribute('aria-sort', direction === 'asc' ? 'ascending' : 'descending');
        }
        cell.replaceChildren(order);
        if (focusColumn === key) focusTarget = order;
      }
      const navigation = node('div', 'pagination');
      if (data.total) {
        const previous = button('Previous', () => render(Math.max(0, offset - 100), query));
        const next = button('Next', () => render(offset + 100, query));
        previous.disabled = offset === 0;
        next.disabled = offset + rows.length >= data.total;
        navigation.append(node('span', 'muted', `${offset + 1}–${offset + rows.length} of ${data.total}`), previous, next);
      }
      const filename = safeFilename([source.setup, 'inventory', query.get('inventory'), query.get('scenario'),
        appliedCoverage === 'all' ? '' : `${appliedCoverage}-CFs`, query.get('hideZeros') === 'true' ? 'no-zeros' : ''].filter(Boolean).join('-'));
      const getExport = async extension => {
        const response = await fetch(`/api/results/inventory/${extension}?${query}`, { headers: { Authorization: `Bearer ${token}` } });
        if (!response.ok) await readResponse(response);
        return response;
      };
      const exportActions = [];
      for (const [extension, label] of [['csv', 'CSV'], ['xlsx', 'Excel']]) {
        exportActions.push(button(`Download table ${label}`, async () => {
          try { downloadBlob(`${filename}.${extension}`, await (await getExport(extension)).blob()); }
          catch (error) { showMessage(error.message, true); }
        }));
      }
      exportActions.push(button('Copy table', async () => {
        try {
          await copyText(getExport('tsv').then(response => response.text()));
          showMessage('Result table copied.');
        } catch (error) { showMessage(error.message, true); }
      }));
      const result = rows.length ? selectableResultTable(grid, data.headings, values, {
        offset, total: data.total, selection: cellSelection, key: query.toString(),
        allRows: async () => d3.tsvParseRows(await (await getExport('tsv')).text()).slice(1),
      }) : grid;
      content.replaceChildren(result, navigation, node('div', 'graph-controls', actionGroup('Export inventory', exportActions)));
      focusTarget?.focus({ preventScroll: true });
    } catch (error) {
      if (current === revision) content.replaceChildren(node('p', 'empty', error.message));
    } finally {
      if (current === revision) content.setAttribute('aria-busy', 'false');
    }
  };
  form.addEventListener('submit', event => { event.preventDefault(); render(); });
  for (const control of [kind, scenario, coverage, hideZeros].filter(Boolean)) control.addEventListener('change', () => {
    handoff.refresh();
    coverage.closest('label').hidden = kind.value === 'technosphere';
    if (appliedQuery?.get('inventory') !== kind.value) advanced.hidden = true;
    render();
  });
  queueMicrotask(render);
  return panel('Reference-flow inventories', [form, handoff.controls, advanced, content]);
}

function inventoryColumnControls(columns, onApply) {
  const form = node('form', 'inventory-filters');
  const groups = node('div');
  const options = node('div', 'inventory-filter-line');
  const groupEditors = new Map();
  const combine = [['all', 'All'], ['any', 'Any']];
  const match = workspaceChoices(options, 'Match column filters', combine);
  const matchField = match.closest('label');
  matchField.hidden = true;
  const clear = button('Clear column filters', () => {
    groupEditors.clear();
    groups.replaceChildren();
    matchField.hidden = true;
    clear.disabled = true;
    add.focus();
    onApply({ columns: [] });
  });
  clear.disabled = true;
  const apply = node('button', 'primary-button', 'Apply column filters');
  apply.type = 'submit';
  const add = button('Add column filter', () => {
    const group = node('fieldset', 'inventory-filter-column', node('legend', '', 'Column filter'));
    const controls = node('div', 'inventory-filter-line');
    const field = workspaceChoices(controls, 'Column', columns.map(({ key, label }) => [key, label]));
    const conditionMode = workspaceChoices(controls, 'Match conditions', combine);
    const conditionModeField = conditionMode.closest('label');
    const conditions = node('div');
    const entries = new Map();
    const removeGroup = () => {
      groupEditors.delete(group);
      group.remove();
      matchField.hidden = groupEditors.size < 2;
      add.focus();
    };
    const addCondition = () => {
      const numeric = columns.find(column => column.key === field.value).numeric;
      const [row, read] = inventoryConditionControls(numeric, () => {
        entries.delete(row);
        row.remove();
        conditionModeField.hidden = entries.size < 2;
        if (entries.size) more.focus();
        else removeGroup();
      });
      entries.set(row, read);
      conditions.append(row);
      conditionModeField.hidden = entries.size < 2;
      return row;
    };
    field.addEventListener('change', () => {
      entries.clear();
      conditions.replaceChildren();
      addCondition();
    });
    const remove = button('Remove column filter', removeGroup);
    const more = button('Add condition', () => addCondition().querySelector('select').focus());
    controls.append(more, remove);
    group.append(controls, conditions);
    addCondition();
    groupEditors.set(group, () => ({
      column: field.value, match: conditionMode.value, conditions: [...entries.values()].map(read => read()),
    }));
    groups.append(group);
    matchField.hidden = groupEditors.size < 2;
    clear.disabled = false;
    field.focus();
  });
  options.append(add, apply, clear);
  form.append(groups, options);
  form.addEventListener('submit', event => {
    event.preventDefault();
    clear.disabled = !groupEditors.size;
    onApply({ match: match.value, columns: [...groupEditors.values()].map(read => read()) });
  });
  return form;
}

function inventoryConditionControls(numeric, onRemove) {
  const textTests = [
    ['contains', 'Contains'], ['does-not-contain', 'Does not contain'], ['equals', 'Equals'], ['does-not-equal', 'Does not equal'],
    ['starts-with', 'Starts with'], ['does-not-start-with', 'Does not start with'],
    ['ends-with', 'Ends with'], ['does-not-end-with', 'Does not end with'],
  ];
  const amountTests = [
    ['equals', 'Equals'], ['does-not-equal', 'Does not equal'], ['at-least', 'At least'], ['at-most', 'At most'], ['between', 'Between'],
  ];
  const row = node('div', 'inventory-filter-line');
  const operator = workspaceChoices(row, 'Condition', numeric ? amountTests : textTests);
  const value = node('input');
  const [caseField, caseSensitive] = settingCheckbox('Case sensitive', false);
  const upper = node('input');
  row.append(settingsField('Value', value));
  if (numeric) {
    value.type = upper.type = 'number';
    value.step = upper.step = 'any';
    value.required = true;
    const upperField = settingsField('Maximum', upper);
    upperField.hidden = true;
    upper.disabled = true;
    row.append(upperField);
    operator.addEventListener('change', () => {
      const between = operator.value === 'between';
      upperField.hidden = !between;
      upper.required = between;
      upper.disabled = !between;
    });
  } else row.append(caseField);
  row.append(button('Remove condition', onRemove));
  return [row, () => ({ operator: operator.value, value: value.value, upper: upper.value, caseSensitive: caseSensitive.checked })];
}

function detailedResultsPanel(resultKind, title, source, caseIndex) {
  const content = node('div');
  const form = node('form', 'project-form');
  const result = node('select');
  result.append(...source.scores.map((item, index) => new Option(resultCaseLabel(item), index)));
  result.value = String(caseIndex ?? source.selectedScore);
  const query = node('input');
  query.type = 'search';
  const group = node('select');
  group.append(new Option('None', 'none'), ...['Name', 'Product', 'Location', 'Database'].map(name => new Option(name, name.toLowerCase())));
  const cutoff = node('input');
  cutoff.type = 'number';
  cutoff.step = 'any';
  cutoff.min = '0';
  cutoff.max = '100';
  cutoff.value = '0';
  const display = node('select');
  const contribution = resultKind !== 'inventory';
  if (contribution) display.append(new Option('Ranking and table', 'both'));
  display.append(new Option('Table', 'table'), new Option('Bar chart', 'chart'));
  const transform = node('select');
  transform.append(new Option('Absolute', 'absolute'), new Option('Share of displayed absolute total', 'relative'));
  const scroll = node('div');
  const cellSelection = {};
  const linked = contribution && resultSelection(source, caseIndex);
  const clearLink = () => { delete linked[resultKind]; refreshSelection(); };
  let refreshSelection = () => {};
  let renderedSelection;
  const settings = () => new URLSearchParams({ id: source.job, case: result.value, kind: resultKind,
    q: query.value, group: group.value, cutoff: cutoff.value || 0, values: transform.value });
  const apply = node('button', 'primary-button', 'Apply filters');
  apply.type = 'submit';
  if (caseIndex === undefined) form.append(settingsField('Reference flow, category and scenario', result));
  const filters = node('div', 'result-option-fields', settingsField('Filter rows', query));
  filters.append(settingsField('Group by', group), settingsField('Minimum share (%)', cutoff),
    settingsField('Display', display), settingsField('Values', transform), apply);
  const presentation = optionDisclosure('Display and filters', filters);
  form.append(presentation);
  content.append(form, scroll);
  let sequence = 0;
  const render = async (offset = 0, selection = settings(), chart = display.value === 'chart') => {
    const current = ++sequence;
    scroll.setAttribute('aria-busy', 'true');
    try {
      const pageQuery = new URLSearchParams(selection);
      pageQuery.set('offset', offset);
      if (contribution) pageQuery.set('plot', 'ranking');
      renderedSelection = linked?.[resultKind]?.id;
      if (renderedSelection) pageQuery.set('selected', renderedSelection);
      const page = await request(`results/table?${pageQuery}`);
      if (sequence !== current) return;
      const grouping = [...group.options].find(option => option.value === selection.get('group'));
      describeOptions(presentation, [display.selectedOptions[0].text,
        grouping?.value !== 'none' && grouping?.text,
        selection.get('q') && `Filter: ${selection.get('q')}`,
        Number(selection.get('cutoff')) > 0 && `Minimum share ${selection.get('cutoff')}%`,
        selection.get('values') === 'relative' && 'Relative values',
      ].filter(Boolean).join(' · '));
      const resolved = page.selected?.row;
      if (resolved?.id === linked?.[resultKind]?.id && resolved) linked[resultKind] = resolved;
      if (!page.rows.length) {
        const absent = linked?.[resultKind];
        const empty = node('p', 'empty', 'No rows match these filters.');
        scroll.replaceChildren(empty);
        refreshSelection = () => {
          const current = linked?.[resultKind];
          scroll.replaceChildren(empty, ...(current ? [contributorDetails(current, resultKind, clearLink, true)] : []));
        };
        if (absent) refreshSelection();
        return;
      }
      const relative = selection.get('values') === 'relative';
      const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 8 });
      const combined = contribution && display.value === 'both';
      const ranking = contribution ? page.ranking : null;
      const rows = chart && !contribution ? page.rows.slice(0, 20) : page.rows;
      const plotRows = ranking?.rows || rows;
      const inspector = node('div', contribution ? 'ranking-selection' : '');
      const marks = [];
      let groupSelection;
      const identity = row => row.id ? `id:${row.id}` : `group:${selection.get('group')}:${row.name}`;
      const select = row => {
        if (row.id) {
          linked[resultKind] = row;
          groupSelection = undefined;
        } else {
          delete linked[resultKind];
          groupSelection = { ...row, group: selection.get('group') };
        }
        refreshSelection();
      };
      refreshSelection = () => {
        if (!contribution) return;
        const selected = linked[resultKind] || groupSelection;
        const visible = selected && marks.find(([row]) => identity(row) === identity(selected));
        const inTable = selected && marks.some(([row, control]) => identity(row) === identity(selected) && control.closest('tr'));
        const position = selected?.id && page.selected?.row.id === selected.id ? page.selected.offset
          : selected && plotRows.some(row => identity(row) === identity(selected)) ? 0 : null;
        const locate = !inTable && position != null ? () => {
          if (chart) display.value = 'both';
          render(position, selection, false);
        } : null;
        for (const [row, control] of marks) {
          const active = !!selected && identity(row) === identity(selected);
          control.setAttribute('aria-pressed', String(active));
          control.closest('tr')?.classList.toggle('result-selected-row', active);
        }
        inspector.replaceChildren(...(selected ? [contributorDetails({ ...selected, ...visible?.[0] }, resultKind,
          () => { groupSelection = undefined; clearLink(); }, !visible, locate)] : []));
      };
      const exportFields = ['name', 'product', 'location', 'database', 'categories', 'unit', 'value'];
      const metadataFields = exportFields.slice(1, 5);
      const fields = contribution ? ['name', 'value', 'unit', ...metadataFields] : ['name', ...metadataFields, 'value', 'unit'];
      const headers = fields.map(field => relative && field === 'value' ? 'Share (%)' : field[0].toUpperCase() + field.slice(1));
      const values = rows.map(row => fields.map(field => row[field]));
      const grid = chart ? null : table(headers, values.map((row, index) => {
        const id = rows[index].id;
        let control = row[0];
        if (contribution) {
          const entry = rows[index];
          control = button(row[0], () => select(entry), 'text-button');
          control.setAttribute('aria-label', contributorLabel(entry));
          if (entry.id) control.dataset.contributorId = entry.id;
          marks.push([entry, control]);
        } else if (id) control = button(row[0], () => openActivity(id), 'text-button');
        return [control, ...row.slice(1).map((value, column) => fields[column + 1] === 'value' ? format.format(value) : value)];
      }));
      const pagination = node('div', 'pagination');
      pagination.append(node('span', 'muted', `${offset + 1}–${offset + rows.length} of ${page.total}`));
      const step = chart && !contribution ? 20 : 100;
      const previous = button('Previous', () => render(Math.max(0, offset - step), selection, chart));
      const next = button('Next', () => render(offset + step, selection, chart));
      previous.disabled = offset === 0;
      next.disabled = offset + rows.length >= page.total;
      pagination.append(previous, next);
      const name = `${safeFilename(source.setup)}-${selection.get('kind')}${contribution ? `-case-${caseIndex + 1}` : ''}`;
      const fetchTable = async extension => {
        const exportQuery = new URLSearchParams(selection);
        if (contribution) exportQuery.set('scope', 'resultCase');
        const response = await fetch(`/api/results/${extension}?${exportQuery}`, { headers: { Authorization: `Bearer ${token}` } });
        if (!response.ok) await readResponse(response);
        return response;
      };
      const results = chart ? null : selectableResultTable(grid, headers, values, {
        offset, total: page.total, selection: cellSelection, key: selection.toString(),
        allRows: async () => d3.tsvParseRows(await (await fetchTable('tsv')).text()).slice(1)
          .map(row => fields.map(field => row[exportFields.indexOf(field)])),
      });
      const exportActions = [];
      for (const [extension, label] of [['csv', 'CSV'], ['xlsx', 'Excel']]) {
        exportActions.push(button(`Download table ${label}`, async () => {
          try { downloadBlob(`${name}.${extension}`, await (await fetchTable(extension)).blob()); }
          catch (error) { showMessage(error.message, true); }
        }));
      }
      exportActions.push(button('Copy table', async () => {
        try {
          await copyText(fetchTable('tsv').then(response => response.text()));
          showMessage('Result table copied.');
        } catch (error) { showMessage(error.message, true); }
      }));
      const exports = node('div', contribution ? 'graph-controls ranking-exports' : 'graph-controls',
        actionGroup('Export table', exportActions));
      const displayParts = [];
      let rankingPanel;
      if (chart || combined) {
        const plot = contribution ? contributionRankingPlot(plotRows, (row, control) => {
          marks.push([row, control]);
          return () => select(row);
        }) : resultBarChart(plotRows);
        const scope = ranking && `${plotRows.length} of ${page.total} filtered contributors · ${format.format(ranking.coverage * 100)}% of gross impact`;
        const omissions = ranking && `Omitted positive ${format.format(ranking.positiveOmitted)} · Omitted avoided ${format.format(ranking.avoidedOmitted)} ${plotRows[0]?.unit || ''}`;
        const basis = 'Shares use the gross magnitude of the full filtered result.';
        if (ranking) {
          const units = plotRows[0]?.unit || '';
          const coverage = new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 1 }).format(ranking.coverage);
          const compact = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
          const values = [
            ['Plotted coverage', `${plotRows.length} of ${page.total.toLocaleString()} contributors · ${coverage} of gross impact`],
            ['Omitted positive', `${compact.format(ranking.positiveOmitted)} ${units}`],
            ['Omitted avoided', `${compact.format(ranking.avoidedOmitted)} ${units}`],
          ];
          const summary = resultMetrics(values, 'ranking-summary');
          if (relative) summary.append(node('span', 'muted', basis));
          displayParts.push(summary);
        }
        rankingPanel = node('div', contribution ? 'graph-scroll contribution-ranking-chart' : 'graph-scroll ranking-chart', plot);
        const captions = ranking ? [resultCaseContext(source, caseIndex), scope, omissions, ...(relative ? [basis] : [])] : [];
        const rules = '.chart-selection{fill:none}[aria-pressed=true] .chart-selection{fill:var(--active)}';
        exports.append(plotExports(name, plot, rules, 'Download chart', { captions, background: contribution }));
      }
      refreshSelection();
      if (contribution) {
        displayParts.push(inspector);
        const layout = node('div', combined ? 'contribution-results contribution-results-split' : 'contribution-results');
        if (rankingPanel) layout.append(rankingPanel);
        if (results) {
          const tablePanel = node('div', 'contribution-result-table', results);
          tablePanel.append(pagination);
          layout.append(tablePanel);
        }
        displayParts.push(layout);
      } else {
        if (rankingPanel) displayParts.push(rankingPanel);
        if (results) displayParts.push(results);
        displayParts.push(pagination);
      }
      scroll.replaceChildren(exports, ...displayParts);
    } catch (error) {
      if (sequence !== current) return;
      if (content.isConnected) showMessage(error.message, true);
      if (!scroll.hasChildNodes()) scroll.append(node('p', 'empty', error.message));
    }
    finally { if (sequence === current) scroll.setAttribute('aria-busy', 'false'); }
  };
  form.addEventListener('submit', event => { event.preventDefault(); render(); });
  for (const control of [result, display, transform, group]) control.addEventListener('change', () => render());
  queueMicrotask(() => render());
  const section = contribution ? node('section', 'panel contribution-results-panel', content) : panel(title, content);
  if (contribution) section.setAttribute('aria-label', 'Contribution ranking and filters');
  section.addEventListener('result-selection', () => {
    if (linked?.[resultKind]?.id && linked[resultKind].id !== renderedSelection) render();
    else refreshSelection();
  });
  return section;
}

function contributorLabel(row) {
  return [...new Set([row.name, row.product, row.categories, row.location, row.database].filter(Boolean))].join(' · ')
    || `Activity ${row.id}`;
}

function contributorDetails(row, kind, clear, hidden, locate) {
  const details = node('div', 'result-inspector');
  details.append(node('strong', '', contributorLabel(row)));
  const description = [row.group && `Grouped by ${row.group}`, !hidden && row.value !== undefined &&
    `${new Intl.NumberFormat(undefined, { maximumSignificantDigits: 8 }).format(row.value)} ${row.unit || ''}`,
    hidden && 'Selected contributor is outside this display.'].filter(Boolean);
  if (description.length) details.append(node('p', 'muted', description.join(' · ')));
  const actions = node('div', 'graph-controls');
  if (row.id) actions.append(button('Open Activity Details', () => openActivity(row.id)));
  if (kind === 'process' && row.id) {
    actions.append(button('Follow in Contribution Tree', () => openTraversal('tree')),
      button('Follow in Sankey', () => openTraversal('sankey')));
  }
  if (locate) actions.append(button('Locate in table', locate));
  actions.append(button('Clear contributor selection', clear));
  details.append(actions);
  return details;
}

function resultMetrics(items, className) {
  const metrics = node('div', `result-metrics ${className}`);
  for (const [caption, value] of items) {
    const item = node('div', 'result-metric', node('span', 'muted', caption));
    item.append(node('strong', '', value));
    metrics.append(item);
  }
  return metrics;
}

function fitPlotText(element, value, width) {
  element.textContent = value;
  if (!element.isConnected || element.getComputedTextLength() <= width) return;
  let start = 0;
  let end = value.length;
  while (start < end) {
    const index = Math.ceil((start + end) / 2);
    element.textContent = `${value.slice(0, index).trimEnd()}…`;
    if (element.getComputedTextLength() <= width) start = index;
    else end = index - 1;
  }
  element.textContent = `${value.slice(0, start).trimEnd()}…`;
}

function observePlotWidth(svg, layout, initialWidth) {
  layout(initialWidth);
  let measured = 0;
  new ResizeObserver(([entry]) => {
    const width = Math.round(entry.contentRect.width);
    if (width < 1 || width === measured) return;
    measured = width;
    requestAnimationFrame(() => { if (svg.isConnected && width === measured) layout(width); });
  }).observe(svg);
}

function contributionRankingPlot(rows, register) {
  const rowHeight = 30;
  const firstRow = 38;
  const lastRow = firstRow + rows.length * rowHeight;
  const height = lastRow + 22;
  const chart = svgNode('svg', { height, role: 'group', class: 'result-bars', 'aria-label': 'Filtered results',
    'font-family': 'system-ui, sans-serif', 'font-size': 12 });
  const extent = d3.max(rows, row => Math.abs(row.value)) || 1;
  const scale = d3.scaleLinear().domain([-extent, extent]).nice(6);
  const domain = scale.domain();
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 5 });
  const axisFormat = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 3, notation: 'compact' });
  const ticks = [domain[0], 0, domain[1]];
  const backdrop = svgNode('rect', { height, fill: 'var(--surface)' });
  const columnTitle = (label, fill = 'var(--muted)', anchor = 'start') =>
    svgNode('text', { y: 23, fill, 'font-size': 11, 'font-weight': 650, 'text-anchor': anchor }, label);
  const divisor = svgNode('line', { x1: 8, y1: 31, y2: 31, stroke: 'var(--edge)' });
  const unit = rows[0]?.unit || '';
  const amountHeading = columnTitle(unit.length <= 14 && unit ? `Impact (${unit})` : 'Impact', 'var(--muted)', 'end');
  const avoided = columnTitle('Avoided', 'var(--negative-bar)', 'middle');
  const positive = columnTitle('Positive', 'var(--positive-bar)', 'middle');
  const rowBands = svgNode('g', { 'aria-hidden': true, fill: 'var(--edge)', 'fill-opacity': .15 });
  const bands = rows.map((_, index) => {
    const stripe = svgNode('rect', { x: 4, y: firstRow + index * rowHeight, height: rowHeight, rx: 3 });
    if (index % 2 === 0) rowBands.append(stripe);
    return stripe;
  });
  const guide = ticks.map(tick => ({
    line: svgNode('line', { y1: firstRow, y2: lastRow, stroke: tick === 0 ? 'var(--muted)' : 'var(--edge)',
      'stroke-width': tick === 0 ? 1.2 : 1 }),
    label: svgNode('text', { y: height - 5, fill: 'var(--muted)', 'text-anchor': 'middle', 'font-size': 10 }, axisFormat.format(tick)),
  }));
  const contributorHeading = columnTitle('Contributor');
  contributorHeading.setAttribute('x', 12);
  chart.append(backdrop, rowBands, divisor, contributorHeading, avoided, positive, amountHeading,
    ...guide.flatMap(({ line, label }) => [line, label]));
  const marks = rows.map((row, index) => {
    const y = firstRow + index * rowHeight;
    const amount = format.format(row.value);
    const label = `${contributorLabel(row)}: ${amount} ${row.unit || ''}`.trim();
    const mark = svgNode('g', { role: 'button', tabindex: 0, 'aria-label': label });
    if (row.id) mark.dataset.contributorId = row.id;
    const selection = svgNode('rect', { class: 'chart-selection', x: 4, y, height: rowHeight, rx: 3 });
    const caption = svgNode('text', { x: 12, y: y + 13, fill: 'var(--ink)', 'font-weight': 600 });
    const context = [...new Set([row.location, row.categories, row.database].filter(Boolean))].join(' · ');
    const provenance = svgNode('text', { x: 12, y: y + 25, fill: 'var(--muted)', 'font-size': 10 });
    const bar = svgNode('rect', { y: y + 8, height: 14, rx: 2, fill: row.value < 0 ? 'var(--negative-bar)' : 'var(--positive-bar)' });
    const value = svgNode('text', { y: y + 19, fill: 'var(--ink)', 'text-anchor': 'end', 'font-variant-numeric': 'tabular-nums' }, amount);
    if (!context) caption.setAttribute('y', y + 19);
    mark.append(svgNode('title', {}, label), selection, caption, provenance, bar, value);
    activateGraphControl(mark, register(row, mark));
    chart.append(mark);
    return { row, context, selection, caption, provenance, bar, value };
  });

  const layout = width => {
    chart.setAttribute('width', width);
    chart.setAttribute('viewBox', `0 0 ${width} ${height}`);
    backdrop.setAttribute('width', width);
    divisor.setAttribute('x2', width - 8);
    amountHeading.setAttribute('x', width - 12);
    const start = Math.floor(width * .45);
    const end = width - 103;
    scale.range([start, end]);
    const zero = scale(0);
    avoided.setAttribute('x', (start + zero) / 2);
    positive.setAttribute('x', (end + zero) / 2);
    bands.forEach(stripe => stripe.setAttribute('width', width - 8));
    for (const [index, tick] of ticks.entries()) {
      const x = scale(tick);
      guide[index].line.setAttribute('x1', x);
      guide[index].line.setAttribute('x2', x);
      guide[index].label.setAttribute('x', x);
    }
    for (const mark of marks) {
      fitPlotText(mark.caption, mark.row.name, start - 23);
      fitPlotText(mark.provenance, mark.context, start - 23);
      mark.selection.setAttribute('width', width - 8);
      mark.value.setAttribute('x', width - 12);
      const impact = scale(mark.row.value);
      mark.bar.setAttribute('x', Math.min(zero, impact));
      mark.bar.setAttribute('width', Math.abs(impact - zero));
    }
    chart.dispatchEvent(new Event('plot-resized'));
  };
  observePlotWidth(chart, layout, 680);
  return chart;
}

function resultBarChart(rows) {
  const height = rows.length * 27 + 38;
  const chart = svgNode('svg', { viewBox: `0 0 640 ${height}`, width: 640, height, role: 'group', class: 'result-bars', 'aria-label': 'Filtered results' });
  const max = d3.max(rows, row => Math.abs(row.value)) || 1;
  const x = d3.scaleLinear().domain([-max, max]).range([182, 532]);
  const zero = x(0);
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 5 });
  chart.append(svgNode('rect', { width: 640, height, fill: 'var(--surface)' }),
    svgNode('line', { x1: zero, x2: zero, y1: 11, y2: height - 24, stroke: 'var(--edge)' }),
    svgNode('text', { x: zero, y: height - 7, 'text-anchor': 'middle', fill: 'var(--muted)' }, '0'));
  const repeated = d3.rollup(rows, group => group.length, row => row.name);
  rows.forEach((row, index) => {
    const line = svgNode('g', { ...(row.id ? { role: 'button', tabindex: 0 } : {}), 'font-family': 'sans-serif', 'font-size': 12 });
    if (row.id) line.dataset.contributorId = row.id;
    const y = 14 + index * 27;
    const end = x(row.value);
    const amount = `${format.format(row.value)} ${row.unit}`;
    const label = `${contributorLabel(row)}: ${amount}`;
    const provenance = repeated.get(row.name) > 1 && (row.categories || row.location || row.database);
    const shortName = provenance ? row.name.slice(0, 15) : row.name.slice(0, 24);
    const markName = `${shortName}${row.name.length > shortName.length ? '…' : ''}${provenance ? ` · ${provenance.slice(0, 11)}` : ''}`;
    line.append(svgNode('title', {}, label), svgNode('rect', { class: 'chart-selection', x: 2, y: y - 1, width: 636, height: 24, rx: 3 }),
      svgNode('text', { x: 12, y: y + 14, fill: 'var(--ink)' }, markName),
      svgNode('rect', { x: Math.min(zero, end), y, width: Math.abs(end - zero), height: 19, rx: 3,
        fill: row.value < 0 ? 'var(--negative-bar)' : 'var(--positive-bar)' }),
      svgNode('text', { x: 631, y: y + 14, 'text-anchor': 'end', fill: 'var(--ink)' }, amount));
    if (row.id) {
      const activate = () => openActivity(row.id);
      line.setAttribute('aria-label', label);
      activateGraphControl(line, activate);
    }
    chart.append(line);
  });
  return chart;
}

function svgNode(name, attributes = {}, label) {
  const element = document.createElementNS('http://www.w3.org/2000/svg', name);
  for (const [attribute, value] of Object.entries(attributes)) element.setAttribute(attribute, value);
  if (label !== undefined) element.textContent = label;
  return element;
}

async function runAnalysis(route, payload, status, run, stop, render) {
  if (run.disabled || activeAnalysisRuns.has(run)) return;
  activeAnalysisRuns.add(run);
  const sequence = viewSequence;
  const retained = Boolean(run.closest('[data-workspace-page], [data-analysis-view]'));
  const canRender = () => retained || sequence === viewSequence;
  const hideWhenIdle = stop.hidden;
  let job;
  let stopRequested = false;
  let finished = false;
  const cancel = async () => {
    try { await request('job/cancel', { id: job }); }
    catch (error) {
      if (finished) return;
      stopRequested = false;
      stop.disabled = false;
      if (canRender()) status.textContent = error.message;
    }
  };
  const stopRun = () => {
    stopRequested = true;
    stop.disabled = true;
    status.textContent = 'Stopping…';
    if (job) cancel();
  };
  run.disabled = true;
  stop.disabled = false;
  stop.hidden = false;
  stop.addEventListener('click', stopRun);
  status.textContent = 'Running…';
  try {
    let state = typeof route === 'function' ? await route() : await request(route, { ...projectContext(), ...payload });
    job = state.id;
    if (stopRequested && state.state === 'running') await cancel();
    while (state.state === 'running') {
      await new Promise(resolve => setTimeout(resolve, 500));
      state = await request(`job?id=${encodeURIComponent(job)}`);
      if (canRender() && state.progress && !stopRequested) status.textContent = state.progress;
    }
    if (!canRender()) return;
    if (state.state === 'complete') {
      status.textContent = 'Complete';
      render(state);
    } else status.textContent = state.error || 'Stopped.';
  } catch (error) { if (canRender()) status.textContent = error.message; }
  finally {
    finished = true;
    activeAnalysisRuns.delete(run);
    run.disabled = false;
    stop.disabled = true;
    stop.hidden = hideWhenIdle;
    stop.removeEventListener('click', stopRun);
  }
}

function openMonteCarlo(previous, requestedScenario) {
  ++viewSequence;
  currentView = 'results';
  markNavigation('results');
  rememberResultView('monte-carlo', () => openMonteCarlo());
  const source = calculation;
  let page = monteCarloViews.get(source);
  if (!page || previous) {
    page = monteCarloPage(source, previous);
    monteCarloViews.set(source, page);
  }
  const scenario = requestedScenario && page[0].querySelector('[aria-label="Scenario"]');
  if (scenario) {
    scenario.value = requestedScenario;
    scenario.dispatchEvent(new Event('change'));
  }
  const title = heading('Monte Carlo', source.setup, { label: 'LCA Results', action: () => navigate('results') });
  view.replaceChildren(title, resultNavigation('Monte Carlo'), ...page);
  view.setAttribute('aria-busy', 'false');
}

function monteCarloPage(source, previous) {
  const form = node('form', 'project-form');
  const iterations = node('input');
  iterations.type = 'number';
  iterations.min = '1';
  iterations.value = previous?.result.iterations ?? 30;
  iterations.required = true;
  const seed = node('input');
  seed.type = 'number';
  seed.min = '0';
  seed.max = String(2 ** 32 - 1);
  seed.value = previous?.result.seed ?? '';
  const scenario = node('select');
  const scenarios = [...new Set(source.scores.map(row => row.scenario).filter(Boolean))];
  if (scenarios.length) {
    scenario.append(...scenarios.map(name => new Option(name, name)));
    if (previous?.result.scenario) scenario.value = previous.result.scenario;
    form.append(settingsField('Scenario', scenario));
  }
  const sources = new Map();
  form.append(settingsField('Iterations', iterations));
  const advanced = node('div', 'result-option-fields', settingsField('Random seed (optional)', seed));
  for (const [key, label] of [['technosphere', 'Technosphere'], ['biosphere', 'Biosphere'], ['cf', 'Characterization factors'], ['parameters', 'Parameters']]) {
    const [field, checkbox] = settingCheckbox(label, previous?.result.includes[key] ?? true);
    sources.set(key, checkbox);
    advanced.append(field);
  }
  const simulationOptions = optionDisclosure('Simulation options', advanced);
  const describeSimulation = () => {
    const excluded = [...sources.values()].filter(input => !input.checked).length;
    describeOptions(simulationOptions, [seed.value && `Seed ${seed.value}`,
      excluded && `${excluded} uncertainty sources excluded`].filter(Boolean).join(' · '));
  };
  advanced.addEventListener('input', describeSimulation);
  describeSimulation();
  form.append(simulationOptions);
  const run = node('button', 'primary-button', 'Run Monte Carlo');
  run.type = 'submit';
  const stop = button('Stop', () => {});
  stop.disabled = true;
  stop.hidden = true;
  const status = node('p', 'muted');
  status.setAttribute('aria-live', 'polite');
  const stale = node('p', 'muted');
  stale.setAttribute('aria-live', 'polite');
  stale.hidden = true;
  const content = node('div');
  let shown = previous;
  const updateScenario = () => {
    const savedScenario = shown?.result.scenario;
    stale.hidden = !savedScenario || savedScenario === scenario.value;
    stale.textContent = stale.hidden ? '' : `Results are for ${savedScenario}. Run Monte Carlo to update them for ${scenario.value}.`;
  };
  const render = job => {
    shown = job;
    content.replaceChildren(monteCarloResults(job));
    updateScenario();
  };
  scenario.addEventListener('change', updateScenario);
  form.append(run, stop, status);
  form.addEventListener('submit', event => {
    event.preventDefault();
    const includes = Object.fromEntries([...sources].map(([key, input]) => [key, input.checked]));
    runAnalysis('results/monte-carlo', { id: source.job, iterations: iterations.valueAsNumber,
      seed: seed.value ? seed.valueAsNumber : null, scenario: scenario.value || null, ...includes }, status, run, stop, render);
  });
  const settings = panel('Simulation settings', [form, stale]);
  settings.dataset.analysisView = 'monte-carlo';
  if (previous) render(previous);
  return [settings, content];
}

function monteCarloResults(job) {
  const content = node('div');
  const tools = node('div', 'project-form');
  const selected = node('select');
  selected.append(...job.result.cases.map((row, index) => new Option(`${row.reference} · ${row.category}`, index)));
  const mode = node('select');
  mode.append(new Option('Compare reference flows', 'compare'), new Option('Selected reference flow', 'single'),
    new Option('Iterations table', 'table'));
  const [labelsField, full] = settingCheckbox('Full labels', false);
  const display = node('div');
  const selectedCase = () => job.result.cases[Number(selected.value)];
  const exportName = (item, single) => safeFilename([job.result.setup, 'Monte-Carlo', single && item.reference, item.category, job.result.scenario]
    .filter(Boolean).join('-'));
  const exportSelection = format => {
    const single = mode.value === 'single';
    return { case: selected.value, scope: single ? 'reference' : 'category', filename: `${exportName(selectedCase(), single)}.${format}` };
  };
  const render = () => {
    const item = selectedCase();
    const cases = job.result.cases.filter(row => row.categoryIndex === item.categoryIndex);
    labelsField.hidden = mode.value === 'table';
    const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
    const deviation = item.sd == null ? '—' : format.format(item.sd);
    const interval = item.sd == null ? '—' : `${format.format(item.interval[0])} to ${format.format(item.interval[2])}`;
    const stats = table(['Mean', 'Standard deviation', 'Median', 'Central 95% interval', 'Unit'], [[format.format(item.mean),
      deviation, format.format(item.interval[1]), interval, item.unit]]);
    if (mode.value === 'table') {
      display.replaceChildren(stats, simulationIterations(cases, item.unit));
      return;
    }
    const single = mode.value === 'single';
    const histogram = simulationHistogram(single ? [item] : cases, item.unit, full.checked);
    display.replaceChildren(stats, node('div', 'graph-scroll', histogram), plotExports(exportName(item, single), histogram));
  };
  tools.addEventListener('change', render);
  const options = optionDisclosure('Display options', settingsField('Display', mode), labelsField);
  const describeDisplay = () => describeOptions(options, mode.selectedOptions[0].text);
  mode.addEventListener('change', describeDisplay);
  describeDisplay();
  tools.append(settingsField('Reference flow and category', selected), options, actionGroup('Export simulation', [
    analysisDownload(job, 'CSV', 'csv', exportSelection), analysisDownload(job, 'Excel', 'xlsx', exportSelection),
    analysisDownload(job, 'full simulation CSV', 'csv'), analysisDownload(job, 'full simulation Excel', 'xlsx'),
  ]),
    button('Open in Sensitivity Analysis', () => {
      const source = calculation;
      const index = source.scores.findIndex(score => sameSimulationCase(score, selectedCase(), job.result.scenario));
      if (!setResultCase(source, index)) return showMessage('This simulation’s Result case is unavailable.', true);
      openSensitivity(job.id);
    }));
  content.append(tools, display);
  render();
  const { iterations, seed, scenario } = job.result;
  const count = iterations === 1 ? '1 iteration' : `${iterations} iterations`;
  return panel([count, `Seed ${seed}`, scenario && `Scenario ${scenario}`].filter(Boolean).join(' · '), content);
}

function sameSimulationCase(score, simulationCase, scenario) {
  return score.referenceIndex === simulationCase.referenceIndex && score.categoryIndex === simulationCase.categoryIndex
    && (score.scenario ?? null) === (scenario ?? null);
}

async function openSensitivity(preferredSimulation, preferredReport) {
  const sequence = ++viewSequence;
  currentView = 'results';
  markNavigation('results');
  rememberResultView('sensitivity', () => openSensitivity());
  const source = calculation;
  const index = source.selectedScore;
  const score = source.scores[index];
  if (!sensitivityViews.has(source)) sensitivityViews.set(source, new Map());
  const cases = sensitivityViews.get(source);
  if (!cases.has(index)) cases.set(index, { selected: null, panels: new Map() });
  const state = cases.get(index);
  const caseControls = resultCaseControls(source, focus => {
    openSensitivity();
    restoreResultCaseFocus(focus);
  });
  const content = node('div', 'analysis-result-surface sensitivity-workspace');
  const headingNode = heading('Sensitivity Analysis', source.setup);
  view.replaceChildren(headingNode, resultNavigation('Sensitivity Analysis'), caseControls.controls, content);
  view.setAttribute('aria-busy', 'false');
  try {
    const { jobs } = await request('jobs');
    if (sequence !== viewSequence) return;
    const simulations = jobs.filter(job => job.kind === 'montecarlo' && job.state === 'complete' && job.sourceJob === source.job
      && job.iterations >= 2 && job.hasUncertainty !== false && (job.scenario ?? null) === (score.scenario ?? null)
      && (!job.cases || job.cases.some(item => sameSimulationCase(score, item, job.scenario))));
    if (!simulations.length) {
      content.append(panel('Monte Carlo inputs', node('p', 'empty', 'Run Monte Carlo with uncertainty to prepare inputs for this Result case.'),
        button('Open Monte Carlo', () => openMonteCarlo(undefined, score.scenario))));
      return;
    }
    const choices = node('select');
    for (const [index, job] of simulations.entries()) {
      const count = job.iterations === 1 ? '1 iteration' : `${job.iterations} iterations`;
      const label = [`Simulation ${simulations.length - index}`, count, `Seed ${job.seed}`, job.scenario && `Scenario ${job.scenario}`]
        .filter(Boolean).join(' · ');
      choices.append(new Option(label, job.id));
    }
    const preferred = preferredReport?.result.provenance.simulation || preferredSimulation || state.selected;
    if (simulations.some(job => job.id === preferred)) choices.value = preferred;
    const settings = node('div', 'project-form', settingsField('Monte Carlo simulation', choices));
    settings.append(button('Open Monte Carlo', () => openMonteCarlo(undefined, score.scenario)));
    const analysisControls = node('div', 'sensitivity-analysis-controls');
    const setup = node('div', 'analysis-views sensitivity-setup',
      panel('Monte Carlo inputs', settings));
    setup.append(analysisControls);
    const outcome = node('div');
    content.append(setup, outcome);
    const showSettings = (entry, report) => {
      analysisControls.replaceChildren(entry.panel);
      outcome.replaceChildren(entry.output);
      entry.refresh(jobs, report);
    };
    let selection = 0;
    let requestedReport = preferredReport;
    const load = async () => {
      const current = ++selection;
      const id = choices.value;
      state.selected = id;
      delete source.analysisAddress;
      writeResultAddress(source);
      const preferred = requestedReport;
      requestedReport = undefined;
      analysisControls.replaceChildren();
      outcome.replaceChildren();
      try {
        const cached = state.panels.get(id);
        if (cached) {
          showSettings(cached, preferred);
          return;
        }
        const job = await request(`job?id=${encodeURIComponent(id)}`);
        if (sequence !== viewSequence || current !== selection) return;
        const simulationCase = job.result.cases.findIndex(item => sameSimulationCase(score, item, job.result.scenario));
        if (simulationCase < 0) {
          outcome.append(node('p', 'empty', 'This simulation does not contain the selected reference flow and impact category.'));
          return;
        }
        if (!Object.values(job.result.includes).some(Boolean)) {
          outcome.append(node('p', 'empty', 'This simulation used no sources of uncertainty.'));
          return;
        }
        if (job.result.iterations < 2) {
          outcome.append(node('p', 'empty', 'Run at least two Monte Carlo iterations before sensitivity analysis.'));
          return;
        }
        const settings = sensitivitySettings(source, index, job, simulationCase);
        state.panels.set(id, settings);
        showSettings(settings, preferred);
      } catch (error) { if (sequence === viewSequence && current === selection) showMessage(error.message, true); }
    };
    choices.addEventListener('change', () => load());
    await load();
  } catch (error) { if (sequence === viewSequence) showMessage(error.message, true); }
}

function sensitivitySettings(source, index, job, simulationCase) {
  const technosphere = node('input');
  const biosphere = node('input');
  for (const control of [technosphere, biosphere]) {
    control.type = 'number';
    control.step = 'any';
    control.min = '0';
    control.max = '99.9';
    control.value = '1';
  }
  const gsa = node('form', 'project-form');
  const start = node('button', 'primary-button', 'Run sensitivity analysis');
  start.type = 'submit';
  const stop = button('Stop', () => {});
  stop.disabled = true;
  const status = node('p', 'muted');
  status.setAttribute('aria-live', 'polite');
  const output = node('div');
  const reports = new Map();
  let available = [];
  let sequence = 0;
  const inputs = () => ({ case: simulationCase, resultCase: index, technosphereCutoff: technosphere.valueAsNumber / 100,
    biosphereCutoff: biosphere.valueAsNumber / 100 });
  const inputKey = () => JSON.stringify(inputs());
  const updateAddress = id => {
    if (!settings.isConnected || calculation !== source || source.section !== 'sensitivity' || source.selectedScore !== index) return;
    source.analysisAddress = id ? { case: index, id } : undefined;
    writeResultAddress(source);
  };
  const matchesSettings = (provenance, values) => provenance?.sourceJob === source.job && provenance.simulation === job.id &&
    provenance.case === index && sameSimulationCase(source.scores[index], provenance, provenance.scenario) &&
    provenance.technosphereCutoff === values.technosphereCutoff && provenance.biosphereCutoff === values.biosphereCutoff;
  const panelFor = report => sensitivityResults(report, source, index);
  const showReport = report => {
    if (output.firstElementChild !== report.panel) output.replaceChildren(report.panel);
    updateAddress(report.id);
  };
  const render = async () => {
    const current = ++sequence;
    const key = inputKey();
    const values = inputs();
    const cached = reports.get(key);
    if (cached) {
      showReport(cached);
      return;
    }
    updateAddress();
    const listing = available.find(item => matchesSettings(item.provenance, values));
    if (listing) {
      output.replaceChildren(node('p', 'muted', 'Loading matching sensitivity report…'));
      try {
        const details = await request(`job?id=${encodeURIComponent(listing.id)}`);
        if (current !== sequence) return;
        if (matchesSettings(details.result?.provenance, values)) {
          const report = { id: details.id, panel: panelFor(details) };
          reports.set(key, report);
          showReport(report);
          return;
        }
      } catch (error) {
        if (current !== sequence) return;
        output.replaceChildren(node('p', 'empty', error.message));
        return;
      }
    }
    output.replaceChildren(node('p', 'empty', 'Run sensitivity analysis for these settings.'));
  };
  const settingsChanged = () => {
    if (!start.disabled) status.textContent = '';
    render();
  };
  const cutoffs = optionDisclosure('Analysis cutoffs', settingsField('Technosphere cutoff (%)', technosphere),
    settingsField('Biosphere cutoff (%)', biosphere));
  const describeCutoffs = () => describeOptions(cutoffs, `Technosphere ${technosphere.value}% · Biosphere ${biosphere.value}%`);
  gsa.addEventListener('input', describeCutoffs);
  describeCutoffs();
  gsa.append(cutoffs, start, stop, status);
  gsa.addEventListener('change', settingsChanged);
  gsa.addEventListener('submit', event => {
    event.preventDefault();
    const selection = inputs();
    const key = JSON.stringify(selection);
    runAnalysis('results/sensitivity', { id: job.id, ...selection }, status, start, stop, report => {
      if (reports.get(key)?.id !== report.id) reports.set(key, { id: report.id, panel: panelFor(report) });
      if (key !== inputKey()) status.textContent = '';
      render();
    });
  });
  const settings = panel('Global sensitivity analysis', gsa);
  settings.dataset.analysisView = 'sensitivity';
  return { panel: settings, output, refresh: (jobs, preferred) => {
    available = jobs.filter(item => item.kind === 'gsa' && item.state === 'complete');
    const provenance = preferred?.result.provenance;
    if (provenance?.simulation === job.id && provenance.case === index) {
      technosphere.value = Number((provenance.technosphereCutoff * 100).toPrecision(15));
      biosphere.value = Number((provenance.biosphereCutoff * 100).toPrecision(15));
      describeCutoffs();
      reports.set(inputKey(), { id: preferred.id, panel: panelFor(preferred) });
    }
    render();
  } };
}

function analysisDownload(job, label, format, selection = () => ({})) {
  return button(`Download ${label}`, async () => {
    try {
      const { filename, ...options } = selection(format);
      const query = new URLSearchParams({ id: job.id, format, ...options });
      const reply = await fetch(`/api/results/analysis-file?${query}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!reply.ok) await readResponse(reply);
      const name = /filename="([^"]+)"/.exec(reply.headers.get('Content-Disposition'))?.[1];
      downloadBlob(filename || name || `analysis.${format}`, await reply.blob());
    } catch (error) { showMessage(error.message, true); }
  });
}

function sensitivityInputLabel(name, type) {
  const [input, output] = name.split(' --> ', 2);
  if (!output) return [input, type];
  const [, process = output] = output.split(' | ', 2);
  const place = process.match(/\s+\[([^\]]+)\]$/);
  return [input, place ? `→ ${place[1]} · ${process.slice(0, place.index)}` : `→ ${process}`];
}

function sensitivityResults(job, source, caseIndex) {
  const result = job.result;
  const filename = safeFilename(`${result.setup}-Sensitivity-${result.reference}-${result.category}-${result.scenario || 'baseline'}`);
  const copy = button('Copy sensitivity table', async () => {
    try {
      const query = new URLSearchParams({ id: job.id, format: 'tsv' });
      const text = fetch(`/api/results/analysis-file?${query}`, { headers: { Authorization: `Bearer ${token}` } }).then(async reply => {
        if (!reply.ok) await readResponse(reply);
        return reply.text();
      });
      await copyText(text);
      showMessage('Sensitivity table copied.');
    } catch (error) { showMessage(error.message, true); }
  });
  const provenance = result.provenance;
  const uncertainty = Object.entries(result.includes || {}).filter(([, enabled]) => enabled)
    .map(([key]) => ({ cf: 'characterization factors' })[key] || key).join(', ');
  const percent = value => new Intl.NumberFormat(undefined, { style: 'percent', maximumSignificantDigits: 8 }).format(value);
  const context = [result.reference, result.category, result.scenario ? `Scenario ${result.scenario}` : 'Baseline'];
  const settingsSummary = provenance ? [`Simulation ${provenance.simulation}`, `${result.iterations} iterations`, `Seed ${result.seed}`,
    `Uncertainty sources ${uncertainty}`,
    `Technosphere cutoff ${percent(provenance.technosphereCutoff)}`, `Biosphere cutoff ${percent(provenance.biosphereCutoff)}`] : [];
  const content = node('div', 'sensitivity-report');
  const label = !source && node('p', 'muted sensitivity-report-context', context.join(' · '));
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
  const [name, kind, delta, confidence, uncertaintyColumn, fullName] =
    ['Shortname (without databases)', 'Type', 'delta', 'delta_conf', 'uncertainty', 'index'].map(header => result.headers.indexOf(header));
  const linked = source && resultSelection(source, caseIndex);
  if (linked && !linked.sensitivity) linked.sensitivity = new Map();
  let selected = linked?.sensitivity.get(job.id);
  const tableButtons = [];
  let plotButtons = [];
  const inspector = node('div', 'result-inspector');
  inspector.hidden = selected === undefined;
  const select = index => {
    selected = index;
    linked?.sensitivity.set(job.id, index);
    syncSelection();
  };
  const syncSelection = () => {
    for (const [index, control] of [...tableButtons, ...plotButtons]) {
      control.setAttribute('aria-pressed', String(index === selected));
      control.closest('tr')?.classList.toggle('result-selected-row', index === selected);
    }
    const row = result.rows[selected];
    inspector.hidden = !row;
    if (!row) return;
    const type = row[kind];
    const interval = Number.isFinite(row[delta]) && Number.isFinite(row[confidence]) ?
      `Delta ${format.format(row[delta])} · interval ${format.format(row[delta] - row[confidence])} to ${format.format(row[delta] + row[confidence])}` : '';
    inspector.replaceChildren(node('strong', '', row[fullName] || row[name]),
      node('p', 'muted', [type, interval, row[uncertaintyColumn]].filter(Boolean).join(' · ')));
    const identities = result.sources?.[selected];
    if (!source || !identities) return;
    const follow = (key, caption, target) => {
      if (!identities[key]) return;
      actions.append(button(caption, () => {
        setResultCase(source, caseIndex);
        linked[target] = { id: identities[key] };
        openDetailedResults(target, resultSections.get(target)[0], true);
      }));
    };
    const actions = node('div', 'graph-controls');
    follow('process', 'Follow consuming process', 'process');
    follow('supplier', 'Follow supplying process', 'process');
    follow('elementary', 'Follow elementary flow', 'elementary');
    if (actions.children.length) inspector.append(actions);
  };
  const displayNames = new Map([[name, 'Input'], [delta, 'Delta'], [confidence, 'Interval half-width'],
    [uncertaintyColumn, 'Uncertainty'], [fullName, 'Full input identity']]);
  const columns = [...new Set([name, delta, confidence, kind, uncertaintyColumn, fullName, ...result.headers.keys()])].filter(index => index >= 0);
  const headers = columns.map(index => displayNames.get(index) || result.headers[index]);
  const values = result.rows.map(row => columns.map(index => row[index]));
  const grid = table(headers, result.rows.map((row, index) => columns.map(column => {
    const value = row[column];
    if (column === name) {
      const control = button('', () => select(index), 'text-button sensitivity-input-label');
      const [input, detail] = sensitivityInputLabel(value, row[kind]);
      control.append(node('span', '', input), node('small', 'muted', detail));
      control.setAttribute('aria-label', `${row[fullName] || value} · ${row[kind]} · Input ${index + 1}`);
      control.title = row[fullName] || value;
      tableButtons.push([index, control]);
      return control;
    }
    return typeof value === 'number' ? format.format(value) : value || '—';
  })));
  const reportTable = node('div', 'sensitivity-report-table', selectableResultTable(grid, headers, values));
  reportTable.setAttribute('role', 'region');
  reportTable.setAttribute('aria-label', 'Sensitivity inputs');
  const chart = node('div', 'sensitivity-report-chart');
  const layout = node('div', 'analysis-views', chart);
  layout.append(reportTable);
  const maximum = node('input');
  maximum.type = 'number';
  maximum.min = '1';
  maximum.max = '9999';
  maximum.value = '10';
  const [plotField, showPlot] = settingCheckbox('Show plot', true);
  const [tableField, showTable] = settingCheckbox('Show table', true);
  const [orientationField, horizontal] = settingCheckbox('Horizontal bars', false);
  const [labelsField, full] = settingCheckbox('Full labels', false);
  const presentation = node('select');
  presentation.append(new Option('Points and intervals', 'intervals'), new Option('Bars', 'bars'));
  const limitField = settingsField('Maximum inputs in plot', maximum);
  const settings = node('div', 'project-form');
  const presentationField = settingsField('Sensitivity plot', presentation);
  settings.append(plotField, tableField, presentationField, limitField, orientationField, labelsField);
  const display = optionDisclosure('Display options', settings);
  const inputs = result.rows.flatMap((row, index) => {
    if (!Number.isFinite(row[delta]) || !Number.isFinite(row[confidence])) return [];
    return [{ index, name: row[name], kind: row[kind], delta: row[delta],
      low: row[delta] - row[confidence], high: row[delta] + row[confidence], confidence: row[confidence] }];
  });
  const render = () => {
    plotButtons = [];
    reportTable.hidden = !showTable.checked;
    chart.hidden = !showPlot.checked;
    layout.classList.toggle('analysis-views-split', !chart.hidden && !reportTable.hidden);
    limitField.hidden = labelsField.hidden = presentationField.hidden = chart.hidden;
    orientationField.hidden = chart.hidden || presentation.value === 'intervals';
    describeOptions(display, [
      showPlot.checked && presentation.selectedOptions[0].text,
      showTable.checked && 'Table',
    ].filter(Boolean).join(' · ') || 'Plot and table hidden');
    if (chart.hidden || !maximum.validity.valid || !maximum.value) return;
    const plotted = inputs.slice(0, maximum.valueAsNumber);
    if (!plotted.length) {
      chart.replaceChildren(node('p', 'empty', 'There are no delta estimates with confidence intervals to plot.'));
      return;
    }
    const series = [...new Set(plotted.map(row => row.kind))];
    const plot = { groups: plotted.map(row => row.name), series, stacked: true, groupUnits: {}, seriesUnits: {},
      title: 'Delta sensitivity index with confidence intervals', unit: 'Delta sensitivity index',
      values: plotted.map(row => series.map(type => row.kind === type ? row.delta : 0)),
      errors: plotted.map(row => series.map(type => row.kind === type ? row.confidence : null)) };
    const surface = presentation.value === 'bars' ? scoreChart(plot, horizontal.checked, full.checked, false) :
      node('div', 'graph-scroll sensitivity-chart', sensitivityIntervals(plotted, series, full.checked, (row, control) => {
        plotButtons.push([row.index, control]);
        return () => select(row.index);
      }));
    const captions = [source ? resultCaseContext(source, caseIndex) : context.join(' · '),
      `${plotted.length} of ${result.rows.length} reported inputs`, ...settingsSummary];
    const plotTools = plotExports(`${filename}-top${maximum.valueAsNumber}`, surface.firstElementChild,
      '.chart-selection{fill:none}[aria-pressed=true] .chart-selection{fill:var(--active)}', 'Download', { captions, background: true });
    chart.replaceChildren(plotTools, surface);
    syncSelection();
  };
  settings.addEventListener('change', render);
  if (label) content.append(label);
  if (provenance) {
    const metrics = resultMetrics([
      ['Sampling', `${result.iterations} iterations · Seed ${result.seed}`],
      ['Uncertainty sources', uncertainty],
      ['Analysis cutoffs', `Technosphere ${percent(provenance.technosphereCutoff)} · Biosphere ${percent(provenance.biosphereCutoff)}`],
      ['Simulation', provenance.simulation],
    ], 'report-provenance');
    content.append(metrics);
  }
  content.append(display, inspector, layout);
  render();
  const report = panel('Global sensitivity results', content, actionGroup('Export sensitivity results', [
    analysisDownload(job, 'CSV files', 'csv', () => ({ filename: `${filename}.zip` })),
    analysisDownload(job, 'Excel', 'xlsx', () => ({ filename: `${filename}.xlsx` })),
    copy,
  ]));
  report.classList.add('analysis-result-surface', 'sensitivity-result-surface');
  return report;
}

function sensitivityIntervals(inputs, types, full, register) {
  const fullLabelWidth = full ? Math.max(240, d3.max(inputs, row => row.name.length) * 7.5 + 22) : 0;
  const rowHeight = 31;
  const firstRow = 37;
  const lastRow = firstRow + inputs.length * rowHeight;
  const height = lastRow + 36;
  const lo = Math.min(0, d3.min(inputs, row => row.low));
  const hi = Math.max(0, d3.max(inputs, row => row.high));
  const x = d3.scaleLinear().domain(lo === hi ? [0, 1] : [lo, hi]).nice(5);
  const format = d3.format('.4~g');
  const svg = svgNode('svg', { height, role: 'group', 'aria-label': 'Delta sensitivity index with confidence intervals',
    'font-family': 'system-ui, sans-serif', 'font-size': 12 });
  if (fullLabelWidth) svg.style.setProperty('--interval-minimum-width', `${fullLabelWidth + 350}px`);
  const backdrop = svgNode('rect', { height, fill: 'var(--surface)' });
  const separator = svgNode('line', { x1: 8, y1: 29, y2: 29, stroke: 'var(--edge)' });
  const columnTitle = (label, anchor) =>
    svgNode('text', { y: 21, fill: 'var(--muted)', 'font-size': 11, 'font-weight': 650, 'text-anchor': anchor }, label);
  const inputHeading = columnTitle('Uncertain input', 'start');
  inputHeading.setAttribute('x', 12);
  const intervalHeading = columnTitle('Estimate and confidence interval', 'middle');
  const deltaHeading = columnTitle('Delta', 'end');
  const axisTitle = svgNode('text', { y: height - 5, 'text-anchor': 'middle', fill: 'var(--muted)', 'font-size': 11 }, 'Delta sensitivity index');
  const ticks = x.ticks(5).map(value => ({
    value,
    line: svgNode('line', { y1: firstRow, y2: lastRow, stroke: value === 0 ? 'var(--muted)' : 'var(--edge)' }),
    label: svgNode('text', { y: lastRow + 14, 'text-anchor': 'middle', fill: 'var(--muted)', 'font-size': 10 }, format(value)),
  }));
  const rowBands = svgNode('g', { 'aria-hidden': true, fill: 'var(--edge)', 'fill-opacity': .15 });
  svg.append(backdrop, rowBands, separator, inputHeading, intervalHeading, deltaHeading, axisTitle,
    ...ticks.flatMap(({ line, label }) => [line, label]));
  const marks = inputs.map((row, index) => {
    const top = firstRow + index * rowHeight;
    const y = top + 15;
    const color = plotSeriesColor(types.indexOf(row.kind));
    const label = `${row.name} · ${row.kind} · Delta ${format(row.delta)} · Interval ${format(row.low)} to ${format(row.high)} · Input ${row.index + 1}`;
    const mark = svgNode('g', { role: 'button', tabindex: 0, 'aria-label': label });
    const stripe = svgNode('rect', { x: 4, y: top, height: rowHeight, rx: 3 });
    if (index % 2 === 0) rowBands.append(stripe);
    const highlight = svgNode('rect', { class: 'chart-selection', x: 4, y: top, height: rowHeight, rx: 3 });
    const caption = svgNode('text', { x: 12, y: top + 13, fill: 'var(--ink)', 'font-weight': 600 });
    const detail = svgNode('text', { x: 12, y: top + 25, fill: 'var(--muted)', 'font-size': 10 });
    const interval = svgNode('line', { y1: y, y2: y, stroke: color, 'stroke-width': 2.5, 'stroke-linecap': 'round' });
    const ends = [row.low, row.high].map(() => svgNode('line', { y1: y - 4, y2: y + 4, stroke: color }));
    const dot = svgNode('circle', { cy: y, r: 4.5, fill: color, stroke: 'var(--surface)' });
    const amount = svgNode('text', { y: y + 4, 'text-anchor': 'end', fill: 'var(--ink)', 'font-variant-numeric': 'tabular-nums' }, format(row.delta));
    mark.append(svgNode('title', {}, label),
      highlight, caption, detail, interval, ...ends, dot, amount);
    activateGraphControl(mark, register(row, mark));
    svg.append(mark);
    return { row, stripe, highlight, caption, detail, interval, ends, dot, amount };
  });
  observePlotWidth(svg, width => {
    const start = fullLabelWidth || Math.floor(width * .46);
    const end = width - 76;
    x.range([start, end]);
    svg.setAttribute('width', width);
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    backdrop.setAttribute('width', width);
    separator.setAttribute('x2', width - 8);
    for (const label of [intervalHeading, axisTitle]) label.setAttribute('x', (start + end) / 2);
    deltaHeading.setAttribute('x', width - 12);
    for (const { value, line, label } of ticks) {
      line.setAttribute('x1', x(value));
      line.setAttribute('x2', x(value));
      label.setAttribute('x', x(value));
    }
    for (const { row, stripe, highlight, caption, detail, interval, ends, dot, amount } of marks) {
      const [input, context] = sensitivityInputLabel(row.name, row.kind);
      if (full) caption.textContent = row.name;
      else fitPlotText(caption, input, start - 22);
      fitPlotText(detail, full ? row.kind : context, start - 22);
      stripe.setAttribute('width', width - 8);
      highlight.setAttribute('width', width - 8);
      interval.setAttribute('x1', x(row.low));
      interval.setAttribute('x2', x(row.high));
      for (const [index, endpoint] of [row.low, row.high].entries()) {
        ends[index].setAttribute('x1', x(endpoint));
        ends[index].setAttribute('x2', x(endpoint));
      }
      dot.setAttribute('cx', x(row.delta));
      amount.setAttribute('x', width - 12);
    }
    svg.dispatchEvent(new Event('plot-resized'));
  }, Math.max(660, fullLabelWidth + 350));
  return svg;
}

function simulationIterations(cases, unit) {
  const size = 50;
  const headers = ['Iteration', ...cases.map(item => `${item.reference} (${unit})`)];
  const sequence = cases[0].samples;
  const rows = sequence.map((_, index) => [index + 1, ...cases.map(item => item.samples[index])]);
  const copy = button('Copy iterations', async () => {
    try {
      await copyText(Promise.resolve([headers, ...rows].map(row => row.join('\t')).join('\n')));
      showMessage('Iterations copied.');
    } catch (error) { showMessage(error.message, true); }
  });
  const pageLabel = node('span', 'muted');
  pageLabel.setAttribute('aria-live', 'polite');
  const cursor = node('div');
  const cellSelection = {};
  let start = 0;
  const first = button('Previous iterations', () => { start -= size; render(); });
  const next = button('Next iterations', () => { start += size; render(); });
  const render = () => {
    const end = Math.min(start + size, rows.length);
    first.disabled = start === 0;
    next.disabled = end === rows.length;
    pageLabel.textContent = `Iterations ${start + 1}–${end} of ${rows.length}`;
    const page = rows.slice(start, end);
    cursor.replaceChildren(selectableResultTable(table(headers, page), headers, page, {
      offset: start, total: rows.length, selection: cellSelection, allRows: () => rows,
    }));
  };
  render();
  const controls = node('div', 'graph-controls');
  controls.append(copy, first, next, pageLabel);
  const result = node('div');
  result.append(controls, cursor);
  return result;
}

function simulationHistogram(cases, unit, full) {
  const series = cases.map(item => {
    let minimum = Infinity;
    let maximum = -Infinity;
    for (const value of item.samples) {
      minimum = Math.min(minimum, value);
      maximum = Math.max(maximum, value);
    }
    return { ...item, minimum, maximum, label: full || item.reference.length <= 44 ? item.reference : `${item.reference.slice(0, 41)}…` };
  });
  const low = Math.min(...series.map(item => item.minimum));
  const high = Math.max(...series.map(item => item.maximum));
  const padding = low === high ? Math.max(Math.abs(low) * 0.1, 0.5) : 0;
  const minimum = low - padding;
  const maximum = high + padding;
  const count = 20;
  const binWidth = (maximum - minimum) / count;
  const histograms = series.map(item => {
    if (item.minimum === item.maximum) return [];
    const bins = Array(count).fill(0);
    for (const sample of item.samples) bins[Math.min(count - 1, Math.floor((sample - minimum) / binWidth))]++;
    return bins.map(value => value / (item.samples.length * binWidth));
  });
  const ceiling = histograms.reduce((peak, bins) => Math.max(peak, ...bins), 0) || 1;
  const wide = Math.max(680, ...series.map(item => item.label.length * 7 + 100));
  const height = 238 + 20 * series.length;
  const chart = svgNode('svg', { viewBox: `0 0 ${wide} ${height}`, width: wide, height, role: 'img',
    'aria-label': 'Monte Carlo score distribution', 'font-family': 'system-ui, sans-serif', 'font-size': 12 });
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 5 });
  const left = 75;
  const right = wide - 44;
  const bottom = 166;
  const x = value => left + (value - minimum) / (maximum - minimum) * (right - left);
  const y = value => bottom - value / ceiling * 128;
  const text = 'var(--ink)';
  chart.append(svgNode('rect', { width: wide, height, fill: 'var(--surface)' }),
    svgNode('text', { x: left, y: 18, fill: text }, 'Probability density'));
  for (const value of [0, ceiling / 2, ceiling]) {
    chart.append(svgNode('line', { x1: left, x2: right, y1: y(value), y2: y(value), stroke: 'var(--edge)' }),
      svgNode('text', { x: left - 7, y: y(value) + 4, 'text-anchor': 'end', fill: text }, format.format(value)));
  }
  for (const value of padding ? [low] : [minimum, (minimum + maximum) / 2, maximum]) {
    chart.append(svgNode('text', { x: x(value), y: 188, 'text-anchor': 'middle', fill: text }, format.format(value)));
  }
  chart.append(svgNode('text', { x: (left + right) / 2, y: 207, 'text-anchor': 'middle', fill: text }, unit));
  series.forEach((item, index) => {
    const color = plotSeriesColor(item.referenceIndex);
    const group = svgNode('g', { role: 'img', 'aria-label': `${item.reference} · Mean ${item.mean} ${unit}` });
    histograms[index].forEach((density, bin) => {
      if (!density) return;
      const start = minimum + binWidth * bin;
      const bar = svgNode('rect', { x: x(start), y: y(density), width: (right - left) / count,
        height: bottom - y(density), fill: color, opacity: 0.42 });
      bar.append(svgNode('title', {}, `${item.reference} · ${format.format(start)} to ${format.format(start + binWidth)} ${unit}`));
      group.append(bar);
    });
    const mean = svgNode('line', { x1: x(item.mean), x2: x(item.mean), y1: 31, y2: bottom, stroke: color, 'stroke-width': 2 });
    mean.append(svgNode('title', {}, `Mean ${format.format(item.mean)} ${unit}`));
    const legendY = 234 + index * 20;
    const legend = svgNode('text', { x: left + 16, y: legendY, fill: text }, item.label);
    legend.append(svgNode('title', {}, item.reference));
    group.append(mean, svgNode('rect', { x: left, y: legendY - 9, width: 10, height: 10, fill: color }), legend);
    chart.append(group);
  });
  return chart;
}

function openTraversal(kind, existing) {
  const viewId = ++viewSequence;
  const source = calculation;
  currentView = 'results';
  markNavigation('results');
  if (existing) setResultCase(source, existing.case);
  rememberResultView(kind, () => openTraversal(kind));
  const caseIndex = source.selectedScore;
  const key = `${source.job}:${kind}:${caseIndex}`;
  const label = kind === 'tree' ? 'Contribution Tree' : 'Sankey';
  const title = heading(label, source.setup, { label: 'LCA Results', action: () => navigate('results') });
  const controls = node('form', 'project-form');
  const cases = resultCaseControls(source, focus => {
    openTraversal(kind);
    restoreResultCaseFocus(focus);
  });
  const cutoff = node('input');
  cutoff.type = 'number';
  cutoff.min = '0.00001';
  cutoff.max = '99.999';
  cutoff.step = 'any';
  cutoff.value = '0.1';
  const mode = node('select');
  mode.append(new Option('Tier depth', 'tier'), new Option('Minimum path impact (%)', 'path'), new Option('Cumulative coverage (%)', 'cumulative'));
  const target = node('input');
  target.type = 'number';
  target.required = true;
  const targets = {
    tier: { min: kind === 'tree' ? 1 : 0, max: 20, step: 1, defaultValue: 3 },
    path: { min: 0.1, max: 100, step: 0.1, defaultValue: 1 },
    cumulative: { min: 1, max: 99, step: 1, defaultValue: 50 },
  };
  const setTarget = value => {
    const { min, max, step, defaultValue } = targets[mode.value];
    Object.assign(target, { min, max, step, value: value ?? defaultValue });
  };
  mode.addEventListener('change', () => setTarget());
  const color = node('select');
  const colors = [['direct', 'Direct impact'], ['process', 'Process'], ['product', 'Product'], ['database', 'Database'], ['location', 'Location']];
  color.append(...colors.map(([key, name]) => new Option(name, key)));
  const aggregate = node('select');
  aggregate.append(new Option('None', ''), new Option('Process', 'name'), new Option('Product', 'product'),
    new Option('Database', 'database'), new Option('Location', 'location'), new Option('Unit', 'unit'));
  const [plotField, showPlot] = settingCheckbox('Show plot', true);
  const [tableField, showTable] = settingCheckbox('Show table', true);
  const submit = node('button', 'primary-button', 'Adjust');
  submit.type = 'submit';
  const stop = button('Stop', () => {
    const running = traversalRuns.get(key);
    if (!running) return;
    running.stopRequested = true;
    stop.disabled = true;
    status.textContent = 'Stopping traversal…';
    if (running.job) cancelTraversal(running);
  });
  stop.disabled = true;
  const status = node('p', 'muted traversal-status');
  status.setAttribute('aria-live', 'polite');
  const graphFields = node('div', 'result-option-fields', settingsField('Engine cutoff (%)', cutoff));
  graphFields.append(settingsField('Adjust by', mode), settingsField('Target', target),
    settingsField('Color by', color), settingsField('Aggregate plot by', aggregate));
  if (kind === 'tree') graphFields.append(plotField, tableField);
  const graphOptions = optionDisclosure('Graph options', graphFields);
  const graphSettings = () => ({ cutoff: Number(cutoff.value), mode: mode.value,
    target: target.valueAsNumber, color: color.value, aggregate: aggregate.value });
  const describeGraph = () => {
    describeOptions(graphOptions, [
      target.value && `${mode.selectedOptions[0].text} ${target.value}`,
      cutoff.value && `Engine cutoff ${cutoff.value}%`,
      color.value !== 'direct' && color.selectedOptions[0].text,
      aggregate.value && `By ${aggregate.selectedOptions[0].text}`,
    ].filter(Boolean).join(' · '));
  };
  graphFields.addEventListener('input', describeGraph);
  graphFields.addEventListener('change', describeGraph);
  controls.append(graphOptions, submit, stop);
  stop.hidden = true;
  controls.classList.add('traversal-controls');
  const content = node('div', 'traversal-content');
  let task;
  const cancelTraversal = async running => {
    try { await request('job/cancel', { id: running.job }); }
    catch (error) {
      if (traversalRuns.get(key) !== running) return;
      running.stopRequested = false;
      running.update(error.message);
    }
  };
  const render = () => {
    if (!task) return;
    const active = traversalViews.get(key);
    if (!active) return;
    const focused = document.activeElement?.closest('.traversal-tree-table tr[data-tree-visit]');
    const focusAction = focused && document.activeElement.dataset.treeAction;
    const sankeyFocus = content.contains(document.activeElement) && document.activeElement?.getAttribute('data-sankey-focus');
    const resultFocus = content.contains(document.activeElement) && document.activeElement?.dataset.resultFocus;
    showPlot.checked = active.showPlot;
    showTable.checked = active.showTable;
    content.replaceChildren(traversalResults(task, active, render, branch => load({ branch }), submit.disabled, source));
    const table = content.querySelector('.traversal-tree-table');
    if (table) {
      table.scrollLeft = active.tableScroll ?? 0;
      table.scrollTop = active.tableScrollTop ?? 0;
      table.addEventListener('scroll', () => {
        active.tableScroll = table.scrollLeft;
        active.tableScrollTop = table.scrollTop;
      });
      if (active.revealVisit !== undefined) {
        table.querySelector(`[data-tree-visit="${active.revealVisit}"]`)?.scrollIntoView({ block: 'nearest' });
        delete active.revealVisit;
      }
    }
    if (focusAction) {
      const visit = content.querySelector(`[data-tree-visit="${focused.dataset.treeVisit}"]`);
      const control = visit?.querySelector(`[data-tree-action="${focusAction}"]:not(:disabled)`) || visit?.querySelector('[data-tree-action="select"]');
      control?.focus({ preventScroll: true });
    }
    if (sankeyFocus) {
      const target = content.querySelector(`[data-sankey-focus="${CSS.escape(sankeyFocus)}"]`) ||
        content.querySelector(`[data-sankey-focus="${CSS.escape(sankeyFocus.replace('branch:', 'process:'))}"]`);
      target?.focus({ preventScroll: true });
    }
    if (resultFocus) {
      const target = content.querySelector(`[data-result-focus="${CSS.escape(resultFocus)}"]`) ||
        content.querySelector(`[data-sankey-focus="process:${active.selected}"], [data-result-focus="sankey-row-${active.selected}"]`);
      target?.focus({ preventScroll: true });
    }
    if (!submit.disabled) status.textContent = task.partial ? 'Partial traversal' : '';
  };
  const watch = running => {
    stop.hidden = false;
    submit.disabled = true;
    stop.disabled = running.stopRequested;
    render();
    running.update = message => {
      if (viewId !== viewSequence) return;
      stop.disabled = running.stopRequested;
      status.textContent = message;
    };
    running.update(running.stopRequested ? 'Stopping traversal…' : running.message);
    running.done.then(failure => {
      if (viewId !== viewSequence) return;
      stop.disabled = true;
      stop.hidden = true;
      submit.disabled = false;
      task = traversalViews.get(key)?.result;
      render();
      if (failure) status.textContent = failure;
    });
  };
  const load = async ({ initial = false, branch } = {}) => {
    if (traversalRuns.has(key)) return;
    const previous = traversalViews.get(key);
    const options = branch == null ? graphSettings() : previous.options;
    const running = { message: branch == null ? `Calculating ${label}…` : 'Expanding suppliers…', stopRequested: false };
    traversalRuns.set(key, running);
    running.done = (async () => {
      try {
        let current = await request('results/traversal', { ...projectContext(), ...options, id: source.job, kind,
          case: caseIndex, cutoff: options.cutoff / 100, initial, prior: task?.job,
          ...(branch == null ? {} : { branch, visible: [...previous.included] }) });
        running.job = current.id;
        if (running.stopRequested && current.state === 'running') await cancelTraversal(running);
        while (current.state === 'running') {
          if (!running.stopRequested && current.progress && running.message !== current.progress) {
            running.message = current.progress;
            running.update(current.progress);
          }
          await new Promise(resolve => setTimeout(resolve, 400));
          current = await request(`job?id=${encodeURIComponent(running.job)}`);
        }
        if (current.state === 'complete') {
          traversalViews.set(key, newTraversalState({ ...current.result, job: current.id }, previous));
        } else return current.error || (!previous && 'Traversal stopped before producing a graph.');
      } catch (error) { return error.message; }
      finally {
        traversalRuns.delete(key);
      }
    })();
    watch(running);
  };
  const initialize = () => {
    const state = traversalViews.get(key);
    const options = state?.options || {};
    cutoff.value = options.cutoff ?? 0.1;
    color.value = options.color ?? 'direct';
    aggregate.value = options.aggregate ?? '';
    const savedMode = Object.hasOwn(targets, options.mode);
    mode.value = savedMode ? options.mode : 'tier';
    setTarget(savedMode ? options.target : undefined);
    describeGraph();
    if (state) {
      task = state.result;
      render();
    }
    const running = traversalRuns.get(key);
    if (running) watch(running);
    else if (!state) {
      task = undefined;
      content.replaceChildren();
      load({ initial: true });
    }
  };
  controls.addEventListener('submit', event => { event.preventDefault(); load(); });
  for (const [control, property] of [[showPlot, 'showPlot'], [showTable, 'showTable']]) {
    control.addEventListener('change', () => {
      const active = traversalViews.get(key);
      if (!active) return;
      active[property] = control.checked;
      render();
    });
  }
  view.replaceChildren(title, resultNavigation(label), cases.controls, panel('Traversal controls', controls), status, content);
  view.setAttribute('aria-busy', 'false');
  if (existing) traversalViews.set(key, newTraversalState(existing, traversalViews.get(key)));
  initialize();
}

function newTraversalState(result, previous) {
  const selection = id => {
    const previousNode = previous?.result.all.nodes.find(item => item.id === id)
      || previous?.result.graph.nodes.find(item => item.id === id);
    return result.graph.nodes.find(item => item.id === id || (result.view === 'sankey'
      && item.activity_id && item.activity_id === previousNode?.activity_id))?.id;
  };
  const continued = Array.isArray(result.adjusted);
  const selected = (continued ? selection(previous?.selected) : undefined) ?? result.graph.nodes[0]?.id;
  const history = continued ? (previous?.history || []).map(selection).filter(id => id != null && id !== selected) : [];
  return { result, options: result.options || {}, selected, history,
    included: new Set(result.graph.nodes.map(node => node.id)), useAll: false,
    plot: previous?.plot ?? (result.view === 'tree' ? 'branches' : 'network'),
    sankeyScope: previous?.sankeyScope ?? 'all',
    showPlot: previous?.showPlot ?? true, showTable: previous?.showTable ?? true,
    presentation: previous?.presentation ?? { direction: 'vertical', flows: true, absolute: true, relative: true },
    viewports: previous?.viewports ?? new Map(), showMinimap: previous?.showMinimap ?? false,
    tableScroll: previous?.tableScroll ?? 0, tableScrollTop: previous?.tableScrollTop ?? 0 };
}

function traversalNetworkControls(presentation, render) {
  const tools = node('div', 'graph-controls traversal-camera-controls');
  tools.setAttribute('role', 'group');
  tools.setAttribute('aria-label', 'Network display');
  const change = (control, key, read) => {
    control.id = `traversal-network-${key}`;
    control.addEventListener('change', () => {
      presentation[key] = read();
      render();
      document.getElementById(control.id)?.focus({ preventScroll: true });
    });
  };
  const direction = node('select');
  direction.append(new Option('Top to bottom', 'vertical'), new Option('Left to right', 'horizontal'));
  direction.value = presentation.direction;
  change(direction, 'direction', () => direction.value);
  tools.append(settingsField('Flow direction', direction));
  for (const [key, caption] of [['flows', 'Flow names'], ['absolute', 'Absolute impact'], ['relative', 'Relative impact']]) {
    const [label, checkbox] = settingCheckbox(caption, presentation[key]);
    change(checkbox, key, () => checkbox.checked);
    tools.append(label);
  }
  return tools;
}

function contextActions(container, label) {
  const menu = node('div', 'context-actions');
  menu.setAttribute('popover', 'manual');
  menu.setAttribute('role', 'dialog');
  menu.setAttribute('aria-label', label);
  menu.tabIndex = -1;
  let trigger;
  const close = () => { if (menu.matches(':popover-open')) menu.hidePopover(); };
  const dismiss = () => {
    close();
    trigger?.focus({ preventScroll: true });
  };
  menu.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      dismiss();
      return;
    }
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
    const enabled = [...menu.querySelectorAll('button:not(:disabled)')];
    if (!enabled.length) return;
    event.preventDefault();
    const index = enabled.indexOf(document.activeElement);
    const delta = event.key === 'ArrowUp' ? -1 : 1;
    enabled[(index + delta + enabled.length) % enabled.length].focus({ preventScroll: true });
  });
  menu.addEventListener('focusout', event => {
    if (menu.contains(event.relatedTarget)) return;
    close();
    if (event.relatedTarget) return;
    const anchor = trigger;
    requestAnimationFrame(() => {
      if (anchor === trigger && anchor?.isConnected && document.activeElement === document.body) {
        anchor.focus({ preventScroll: true });
      }
    });
  });
  container.addEventListener('pointerdown', event => {
    if (!menu.contains(event.target) && !trigger?.contains(event.target)) close();
  }, true);
  menu.addEventListener('click', event => {
    if (event.target.closest('button')?.parentElement === menu) dismiss();
  }, true);
  const show = (anchor, event, options, alignToAnchor = false) => {
    close();
    trigger = anchor;
    trigger.focus({ preventScroll: true });
    menu.replaceChildren(...options.map(option => {
      if (option instanceof HTMLElement) return option;
      const [text, action, disabled = false] = option;
      const control = button(text, () => action());
      control.disabled = disabled;
      return control;
    }));
    menu.showPopover();
    const bounds = trigger.getBoundingClientRect();
    const x = alignToAnchor || event.type === 'keydown' || !event.clientX ? bounds.left : event.clientX;
    const y = alignToAnchor || event.type === 'keydown' || !event.clientY ? bounds.bottom : event.clientY;
    menu.style.left = `${Math.max(8, Math.min(x, innerWidth - menu.offsetWidth - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(y, innerHeight - menu.offsetHeight - 8))}px`;
    (menu.querySelector('button:not(:disabled)') || menu).focus({ preventScroll: true });
  };
  return { menu, show, dismiss };
}

function sankeyProcessActions(container) {
  const { menu, show } = contextActions(container, 'Process actions');
  menu.classList.add('sankey-process-menu');
  const openProcess = (item, card, event) => show(card, event, [
    ['Open Activity Details', () => openActivity(item.activity_id, undefined, { followProcessor: true }),
      item.is_aggregate || !item.activity_id],
  ]);
  return { menu, openProcess };
}

function traversalPaths(graph) {
  const parents = new Map();
  const children = new Map(graph.nodes.map(row => [row.id, []]));
  const hasConsumer = new Set();
  for (const edge of graph.edges) {
    children.get(edge.target_id)?.push(edge.source_id);
    hasConsumer.add(edge.source_id);
  }
  const queue = graph.nodes.filter(row => row.tier === 0 || !hasConsumer.has(row.id)).map(row => row.id);
  const visited = new Set(queue);
  for (const target of queue) for (const source of children.get(target) || []) {
    if (visited.has(source)) continue;
    parents.set(source, target);
    visited.add(source);
    queue.push(source);
  }
  return id => {
    const path = [id];
    while (parents.has(path.at(-1))) path.push(parents.get(path.at(-1)));
    return path.reverse();
  };
}

function signedImpactGlyph(value, scale) {
  const ends = [scale(0), scale(value)];
  const svg = svgNode('svg', { class: 'branch-impact', width: 78, height: 13, viewBox: '0 0 78 13', 'aria-hidden': true });
  svg.append(svgNode('rect', { x: 1, y: 3, width: 76, height: 7, rx: 3, fill: 'var(--edge)', opacity: .35 }),
    svgNode('line', { x1: ends[0], x2: ends[0], y1: 1, y2: 12, stroke: 'var(--muted)', opacity: .65 }),
    svgNode('rect', { x: Math.min(...ends), y: 3, width: Math.abs(ends[0] - ends[1]), height: 7, rx: 2,
      fill: value < 0 ? 'var(--negative-bar)' : 'var(--positive-bar)' }));
  return svg;
}

function branchProfilePlot(rows, extent, unit, selected) {
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
  const labels = rows.map(([row, path]) => `${'  '.repeat(Math.min(path.length - 1, 7))}${contributorLabel(row)} · Visit ${row.id}`);
  const labelWidth = Math.max(195, (d3.max(labels, label => label.length) || 0) * 7 + 16);
  const width = labelWidth + 510;
  const height = 30 + rows.length * 24;
  const svg = svgNode('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': 'Contribution branch profile' });
  svg.append(svgNode('rect', { width, height, fill: 'var(--surface)' }));
  const metrics = [['Direct impact', 'direct_emissions_score'], ['Cumulative impact', 'cumulative_score']];
  for (const [i, [title]] of metrics.entries()) {
    svg.append(svgNode('text', { x: labelWidth + i * 250, y: 18, fill: 'var(--ink)' }, `${title} (${unit})`));
  }
  const x = d3.scaleLinear().domain([-extent, extent]).range([0, 145]);
  rows.forEach(([row], index) => {
    const y = 37 + index * 24;
    if (row.id === selected || index % 2 === 0) {
      svg.append(svgNode('rect', { y: y - 16, width, height: 24, fill: row.id === selected ? 'var(--active)' : 'var(--edge)',
        opacity: row.id === selected ? 1 : .15 }));
    }
    svg.append(svgNode('text', { x: 8, y, fill: 'var(--ink)', 'xml:space': 'preserve' }, labels[index]));
    for (const [i, [, key]] of metrics.entries()) {
      const left = labelWidth + i * 250;
      const value = row[key];
      const zero = left + x(0);
      const end = left + x(value || 0);
      svg.append(svgNode('line', { x1: zero, x2: zero, y1: y - 13, y2: y + 4, stroke: 'var(--edge)' }),
        svgNode('rect', { x: Math.min(zero, end), y: y - 8, height: 8, width: Math.abs(end - zero),
          fill: value < 0 ? 'var(--negative-bar)' : 'var(--positive-bar)' }),
        svgNode('text', { x: left + 152, y, fill: 'var(--ink)' }, value == null ? '—' : format.format(value)));
    }
  });
  return svg;
}

function traversalResults(result, state, render, expand, busy, source) {
  const container = node('div', `traversal-results analysis-result-surface ${result.view === 'sankey' ? 'sankey-results' : 'tree-results'}`);
  const tree = result.view === 'tree';
  const branches = tree && state.plot === 'branches';
  const graph = state.useAll ? result.all : result.graph;
  const nodes = graph.nodes.filter(node => state.included.has(node.id));
  const edges = graph.edges.filter(edge => state.included.has(edge.source_id) && state.included.has(edge.target_id));
  const graphNodes = new Map(graph.nodes.map(row => [row.id, row]));
  const calculatedPath = traversalPaths(result.all);
  const displayPath = state.useAll ? calculatedPath : traversalPaths(graph);
  const linked = resultSelection(source, result.case);
  const matches = item => !!linked.process?.id && item.activity_id != null && String(item.activity_id) === linked.process.id;
  const visibleMatches = nodes.filter(matches);
  const calculatedMatches = result.all.nodes.filter(matches);
  const savedVisit = tree ? linked.treeVisits.get(linked.process?.id) : undefined;
  if (linked.process && !matches(graphNodes.get(state.selected) || {})) {
    state.selected = visibleMatches.find(row => row.id === savedVisit)?.id ?? visibleMatches[0]?.id;
  } else if (tree && visibleMatches.some(row => row.id === savedVisit)) state.selected = savedVisit;
  else if (!linked.process && !state.included.has(state.selected)) state.selected = nodes[0]?.id;
  const visibleSuppliers = new Map();
  for (const edge of edges) {
    if (!visibleSuppliers.has(edge.target_id)) visibleSuppliers.set(edge.target_id, []);
    visibleSuppliers.get(edge.target_id).push(edge.source_id);
  }
  const hiddenSuppliers = new Set(result.all.edges.filter(edge => !state.included.has(edge.source_id)).map(edge => edge.target_id));
  const active = nodes.find(node => state.selected === node.id);
  const select = (identifier, track = true) => {
    const item = graphNodes.get(identifier);
    if (!item) return;
    if (track && state.selected !== identifier && state.selected != null) state.history.push(state.selected);
    state.selected = identifier;
    if (item.activity_id != null) {
      const id = String(item.activity_id);
      linked.process = { ...(linked.process?.id === id ? linked.process : {}), ...item, id };
      if (tree) linked.treeVisits.set(id, identifier);
    } else delete linked.process;
    render();
  };
  const collapse = identifier => {
    const process = nodes.find(node => node.id === identifier);
    const queue = [identifier];
    const visited = new Set([identifier, ...(process?.ancestor_ids || [])]);
    for (const root of queue) for (const supplier of visibleSuppliers.get(root) || []) {
      if (!visited.has(supplier)) {
        visited.add(supplier);
        state.included.delete(supplier);
        queue.push(supplier);
      }
    }
    if (!state.included.has(state.selected)) state.selected = identifier;
    render();
  };
  const graphControls = node('div', 'graph-controls');
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
  const quantity = (amount, unit) => amount == null ? '—' : [format.format(amount), unit].filter(Boolean).join(' ');
  const basename = safeFilename(`${source.setup}-${result.view}-case-${result.case + 1}`);
  const coverage = values => !result.score ? '—' : `${format.format(d3.sum(values, row => row.direct_emissions_score) / Math.abs(result.score) * 100)}%`;
  const metrics = resultMetrics([
    [tree ? 'Displayed visits' : 'Displayed processes', `${nodes.length.toLocaleString()} of ${result.all.nodes.length.toLocaleString()} calculated`],
    ['Displayed direct impact', coverage(nodes)],
    ['Calculated direct impact', coverage(result.all.nodes)],
  ], 'traversal-coverage');
  metrics.append(node('span', 'muted result-metric-basis', 'Signed direct impact as a share of the result score magnitude.'));
  container.append(metrics);
  if (linked.process) {
    const selected = node('div', 'result-inspector');
    selected.append(node('strong', '', contributorLabel(linked.process)));
    if (visibleMatches.length) {
      selected.append(node('p', 'muted', tree ? `${visibleMatches.length} visible of ${calculatedMatches.length} calculated visits`
        : 'Selected process is displayed.'));
    } else {
      selected.append(node('p', 'muted', calculatedMatches.length ? 'Selected process is outside the displayed traversal.'
        : 'Selected process is outside the calculated traversal. Change the cutoff or target and use Adjust to search farther.'));
    }
    const links = node('div', 'graph-controls');
    const savedHidden = savedVisit !== undefined && !visibleMatches.some(row => row.id === savedVisit);
    if (calculatedMatches.length > visibleMatches.length || (savedHidden && calculatedMatches.some(row => row.id === savedVisit))) {
      links.append(button('Reveal selected process', () => {
        const visibleActivities = new Set(nodes.map(item => item.activity_id));
        state.useAll = true;
        if (!tree) state.included = new Set(result.all.nodes.filter(item => visibleActivities.has(item.activity_id)).map(item => item.id));
        for (const match of calculatedMatches) for (const id of calculatedPath(match.id)) state.included.add(id);
        state.selected = calculatedMatches.find(row => row.id === savedVisit)?.id ?? calculatedMatches[0].id;
        if (tree) state.revealVisit = state.selected;
        render();
      }));
    }
    links.append(button('Open Activity Details', () => openActivity(linked.process.id)),
      button('Follow in Process contributions', () => openDetailedResults('process', 'Process contributions', true)),
      button(tree ? 'Follow in Sankey' : 'Follow in Contribution Tree', () => openTraversal(tree ? 'sankey' : 'tree')),
      button('Clear process selection', () => { delete linked.process; render(); }));
    selected.append(links);
    container.append(selected);
  }
  const showAll = button('Show all', () => {
    state.useAll = true;
    state.included = new Set(result.all.nodes.map(node => node.id));
    render();
  });
  const restore = button('Restore adjusted view', () => {
    state.useAll = Array.isArray(result.adjusted);
    state.included = new Set(result.adjusted || result.graph.nodes.map(node => node.id));
    render();
  });
  showAll.disabled = restore.disabled = busy;
  graphControls.append(showAll, restore);
  if (active) {
    const expandSuppliers = button('Expand suppliers', () => expand(active.id));
    const collapseSuppliers = button('Collapse suppliers', () => collapse(active.id));
    expandSuppliers.disabled = collapseSuppliers.disabled = busy;
    graphControls.append(expandSuppliers, collapseSuppliers);
    if (active.activity_id && !linked.process) graphControls.append(button('Open Activity Details', () => openActivity(active.activity_id, undefined,
      { followProcessor: result.view === 'sankey' }), 'primary-button'));
  }
  const previous = button('Previous selection', () => {
    const identifier = state.history.pop();
    select(identifier, false);
  });
  previous.disabled = !state.history.length;
  graphControls.append(previous);
  let focusedLinks;
  if (tree) {
    const plot = node('select');
    plot.append(new Option('Branch rows', 'branches'), new Option('Vertical tiers', 'partition'), new Option('Horizontal tiers', 'horizontal'),
      new Option('Sunburst', 'sunburst'), new Option('Treemap', 'treemap'), new Option('Tree', 'network'));
    plot.value = state.plot;
    plot.dataset.resultFocus = 'tree-plot';
    plot.addEventListener('change', () => { state.plot = plot.value; render(); });
    graphControls.append(settingsField('Plot', plot));
    if (branches && active) {
      const path = node('ol', 'traversal-crumbs');
      for (const id of displayPath(active.id)) {
        const item = graphNodes.get(id);
        const crumb = node('li', '', [item.name || item.product, item.location].filter(Boolean).join(' · '));
        crumb.title = contributorLabel(item);
        path.append(crumb);
      }
      const selectedPath = node('div', 'traversal-path', node('strong', '', `Visit ${active.id}`));
      selectedPath.append(path);
      container.append(selectedPath);
    }
  } else {
    const scope = node('select');
    scope.append(new Option('Focused process', 'focus'), new Option('Full overview', 'all'));
    scope.value = state.sankeyScope;
    scope.dataset.resultFocus = 'sankey-scope';
    scope.addEventListener('change', () => { state.sankeyScope = scope.value; render(); });
    graphControls.append(settingsField('Sankey view', scope));
    if (state.sankeyScope === 'focus') graphControls.append(button('Return to full graph', () => {
      const surface = container.parentElement;
      state.sankeyScope = 'all';
      render();
      surface?.querySelector('[data-result-focus="sankey-scope"]')?.focus();
    }));
    if (active) {
      const connections = edges.filter(edge => edge.source_id === active.id || edge.target_id === active.id);
      const links = connections.map(edge => {
        const supplier = edge.target_id === active.id;
        const other = graphNodes.get(supplier ? edge.source_id : edge.target_id);
        const control = button(contributorLabel(other), () => select(other.id), 'text-button');
        control.dataset.resultFocus = `link-${active.id}-${other.id}-${supplier}`;
        control.title = contributorLabel(other);
        const direction = node('span', supplier ? 'sankey-link-supplier' : 'sankey-link-consumer', supplier ? 'Supplier' : 'Consumer');
        const signed = node('span', edge.impact_cumulative < 0 ? 'avoided-impact' : '', quantity(edge.impact_cumulative, result.unit));
        return [direction, control, signed, quantity(edge.amount, edge.amount_unit)];
      });
      const linkMetrics = resultMetrics([
        ['Solved direct impact', quantity(active.direct_emissions_score, result.unit)],
        ['Visible links', links.length.toLocaleString()],
      ], 'sankey-link-metrics');
      focusedLinks = panel('Focused links', [
        node('p', 'sankey-focus-label', contributorLabel(active)), linkMetrics,
        links.length ? table(['Direction', 'Process', 'Signed path impact', 'Physical exchange'], links)
          : node('p', 'empty sankey-no-links', 'Use Expand suppliers or Adjust to show links for this process.'),
      ]);
      focusedLinks.classList.add('sankey-link-inspector');
    }
  }
  const layout = node('div', 'analysis-views traversal-workspace');
  const showFocusedSankey = !tree && state.sankeyScope === 'focus';
  if (state.showPlot && !branches && nodes.length && (!showFocusedSankey || active)) {
    const included = item => item.is_aggregate ? item.constituent_uids.every(id => state.included.has(id)) : state.included.has(item.click_uid);
    const segments = (state.useAll ? result.fullPlot : result.plot)?.segments?.filter(included);
    const grouped = state.useAll ? result.fullGroupedGraph : result.groupedGraph;
    const focus = showFocusedSankey && active;
    const incident = focus ? edges.filter(edge => edge.source_id === active.id || edge.target_id === active.id) : [];
    const neighborhood = new Set(focus ? [active.id, ...incident.flatMap(edge => [edge.source_id, edge.target_id])] : []);
    const [plotNodes, plotEdges] = focus ? [nodes.filter(row => neighborhood.has(row.id)), incident]
      : grouped ? [grouped.nodes.filter(included), grouped.edges] : [nodes, edges];
    const usePartition = state.plot !== 'network' && segments?.length;
    const fill = traversalFills(result.score);
    const sankey = result.view === 'sankey' ? sankeyProcessActions(container) : null;
    const branch = item => {
      if (item.is_aggregate) return;
      const show = item.has_hidden_suppliers || hiddenSuppliers.has(item.id);
      const ancestors = new Set(item.ancestor_ids);
      const hide = visibleSuppliers.get(item.id)?.some(supplier => supplier !== item.id && !ancestors.has(supplier));
      if (show || hide) return { expand: show, disabled: busy, activate: () => (show ? expand : collapse)(item.id) };
    };
    const svg = usePartition
      ? contributionDiagram(segments, state.selected, select, state.plot, fill)
      : networkDiagram({
        nodes: plotNodes.map(item => ({
          ...item, fill: fill(item), kind: 'process', process_id: item.click_uid, rank: -item.tier, is_center: item.tier === 0,
        })),
        edges: plotEdges.map(edge => ({
          ...edge, weight: Math.max(1.5, Math.min(32, edge.weight || 1)),
        })),
      }, state.selected, select, state.presentation, undefined, sankey && { branch, openProcess: sankey.openProcess });
    const graphRules = `.network-card rect{stroke:var(--edge);stroke-width:1.4px}
      .network-card rect:not(.colored){fill:var(--surface)}.network-card text{fill:var(--ink);font:600 12px system-ui}
      .network-card.center rect{stroke:var(--positive-bar);stroke-width:2px}
      .network-card.selected rect{stroke:var(--positive-bar);stroke-width:3px}
      .network-card text.secondary{fill:var(--muted);font-weight:400}.network-edge{fill:none}
      .network-edge:not([data-path-impact]){stroke:var(--muted)}
      .network-edge.waste{stroke:var(--negative-bar);stroke-dasharray:4 3}
      .network-branch-control rect{fill:var(--surface);stroke:var(--edge)}.network-branch-control polygon{fill:var(--ink)}
      .sankey-result-plot .network-card.selected rect:first-child{stroke:var(--accent);stroke-width:2.5px}`;
    if (!tree) svg.classList.add('sankey-result-plot');
    graphControls.append(plotExports(`${basename}-graph`, svg, graphRules, 'Download graph', {
      background: true, copyLabel: 'Copy graph image',
      captions: [resultCaseContext(source, result.case), `${focus ? 'Focused process' : 'Traversal overview'} · ${plotNodes.length} nodes · ${plotEdges.length} links`],
    }));
    const canvas = graphViewport(svg, state, !usePartition ? result.view : undefined, Boolean(focus));
    if (focus) canvas.prepend(node('p', 'muted sankey-graph-scope', `Focused graph · ${plotNodes.length} processes · ${plotEdges.length} links`));
    if (!usePartition) {
      const network = traversalNetworkControls(state.presentation, render);
      if (tree) canvas.prepend(network);
      else canvas.append(network);
    }
    const legend = traversalLegend((result.options?.color || 'direct') === 'direct', !usePartition);
    if (legend.children.length) {
      if (tree) canvas.prepend(legend);
      else canvas.append(legend);
    }
    if (!tree) {
      graphControls.classList.add('traversal-main-tools');
      container.append(graphControls);
    }
    const graphPanel = panel(tree ? 'Contribution plot' : 'Unique-process Sankey', canvas, tree ? graphControls : undefined);
    graphPanel.classList.add('traversal-graph-panel');
    layout.append(graphPanel);
    if (focusedLinks) {
      layout.classList.add('analysis-views-split');
      layout.append(focusedLinks);
    }
    container.append(layout);
    if (sankey) container.append(sankey.menu);
  } else {
    if (!branches || !nodes.length || (!state.showTable && !state.showPlot)) container.append(graphControls);
    if (showFocusedSankey && !active) container.append(node('p', 'muted', 'Show the full overview or reveal the selected process.'));
  }
  if ((state.showTable || (branches && state.showPlot)) && nodes.length) {
    const controls = node('div', 'graph-controls');
    if (branches) controls.append(...graphControls.children);
    const tableExports = [];
    const exportRows = async format => {
      const response = await fetch('/api/results/traversal/export', {
        method: 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...projectContext(), id: result.job, format, expanded: state.useAll,
          nodes: ordered.map(item => item.id), selected: state.selected }),
      });
      if (!response.ok) await readResponse(response);
      return response;
    };
    for (const [extension, label] of [['csv', 'CSV'], ['xlsx', 'Excel']]) {
      tableExports.push(button(`Download traversal ${label}`, async () => {
        try { downloadBlob(`${basename}-traversal.${extension}`, await (await exportRows(extension)).blob()); }
        catch (error) { showMessage(error.message, true); }
      }));
    }
    tableExports.push(button('Copy traversal table', async () => {
      try {
        await copyText(exportRows('tsv').then(response => response.text()));
        showMessage('Traversal table copied.');
      } catch (error) { showMessage(error.message, true); }
    }));
    controls.append(actionGroup('Export table', tableExports));
    const connections = new Map();
    for (const edge of edges) {
      if (!connections.has(edge.source_id)) connections.set(edge.source_id, edge);
    }
    const columns = tree ? ['Process', 'Direct impact', 'Cumulative impact', 'Suppliers', 'Tier', 'Path impact', 'Incoming flow',
      'Product', 'Location', 'Database', 'Direct impact (%)', 'Flow amount'] :
      ['Process', 'Direct impact', 'Cumulative impact', 'Path impact', 'Tier', 'Incoming flow'];
    const showBranchPlot = branches && state.showPlot;
    const profileOnly = showBranchPlot && !state.showTable;
    const extent = showBranchPlot ? (d3.max(nodes, row => Math.max(Math.abs(row.direct_emissions_score || 0), Math.abs(row.cumulative_score || 0))) || 1) : 1;
    const scale = d3.scaleLinear().domain([-extent, extent]).range([1, 77]);
    const metric = value => {
      const label = quantity(value, result.unit);
      if (!showBranchPlot || value == null) return label;
      const body = node('div', 'branch-metric', signedImpactGlyph(value, scale));
      body.append(node('span', '', label));
      return body;
    };
    const paths = branches ? nodes.map(item => [item, displayPath(item.id)]).sort((a, b) => {
      const index = a[1].findIndex((id, i) => id !== b[1][i]);
      return index < 0 ? a[1].length - b[1].length : (b[1][index] === undefined ? 1 : a[1][index] - b[1][index]);
    }) : [];
    const ordered = branches ? paths.map(([row]) => row) : nodes;
    if (showBranchPlot) {
      const plot = branchProfilePlot(paths, extent, result.unit, state.selected);
      controls.append(plotExports(`${basename}-branches`, plot, '', 'Download graph', {
        background: true, copyLabel: 'Copy graph image',
        captions: [resultCaseContext(source, result.case), `Contribution branches · ${nodes.length} visible visits`],
      }));
    }
    const rows = ordered.map(item => {
      const connection = connections.get(item.id);
      const label = item.name || item.product;
      const name = button(label, () => select(item.id), 'text-button');
      if (item.activity_id != null) name.dataset.contributorId = item.activity_id;
      name.setAttribute('aria-pressed', String(state.selected === item.id));
      name.title = contributorLabel(item);
      const directImpact = metric(item.direct_emissions_score);
      const cumulativeImpact = metric(item.cumulative_score);
      const path = `${format.format(item.path_pct)}%`;
      const incoming = quantity(connection?.amount, connection?.amount_unit);
      if (!tree) {
        name.dataset.resultFocus = `sankey-row-${item.id}`;
        return [name, directImpact, cumulativeImpact, path, item.tier, incoming];
      }
      name.dataset.treeAction = 'select';
      const branchActions = node('div', 'traversal-row-actions');
      const shown = visibleSuppliers.has(item.id);
      // An unopened branch can contain avoided impact even when cumulative impact is smaller than direct impact.
      const canExpand = item.has_hidden_suppliers || hiddenSuppliers.has(item.id) || (!item.is_terminal && !shown);
      for (const [action, allowed, perform] of [
        ['Expand', canExpand, expand], ['Collapse', shown, collapse],
      ]) {
        if (!allowed) continue;
        const control = button(action, () => perform(item.id));
        control.setAttribute('aria-label', `${action} suppliers for ${label}`);
        control.dataset.treeAction = action.toLowerCase();
        control.disabled = busy;
        branchActions.append(control);
      }
      const direct = item.direct_pct == null ? '—' : `${format.format(item.direct_pct)}%`;
      const branchLabel = branches ? node('div', 'branch-label', name) : name;
      if (branches) {
        const depth = Math.min(displayPath(item.id).length - 1, 5);
        branchLabel.style.setProperty('--branch-depth', depth);
        branchLabel.toggleAttribute('data-indented', depth > 0);
        const provenance = [item.location, item.database].filter(Boolean).join(' · ');
        if (provenance) branchLabel.append(node('small', 'muted', provenance));
      }
      return [branchLabel, directImpact, cumulativeImpact, branchActions, item.tier, path, incoming,
        item.product, item.location, item.database, direct, quantity(item.supply_amount, item.supply_unit)];
    });
    const profile = [0, 1, 2, 3];
    const grid = profileOnly ? table(profile.map(index => columns[index]), rows.map(row => profile.map(index => row[index]))) : table(columns, rows);
    [...grid.querySelector('tbody').rows].forEach((row, index) => {
      const item = ordered[index];
      row.classList.toggle('result-linked-row', matches(item));
      row.classList.toggle('result-selected-row', state.selected === item.id);
      if (tree) row.dataset.treeVisit = item.id;
    });
    if (tree) {
      grid.classList.add('traversal-tree-table');
      grid.tabIndex = 0;
      grid.setAttribute('role', 'region');
      grid.setAttribute('aria-label', 'Contribution Tree table');
    }
    const tablePanel = panel(branches ? 'Contribution branches' : 'Process impacts', grid, controls);
    tablePanel.classList.add('traversal-table-panel');
    if (tree && layout.parentNode === container) {
      layout.classList.add('analysis-views-split');
      layout.append(tablePanel);
    } else container.append(tablePanel);
  }
  return container;
}

function graphViewport(svg, state, networkView, focused = false) {
  const { width, height } = svg.viewBox.baseVal;
  const direction = networkView && state.presentation.direction;
  const plot = direction ? `${focused ? 'focused' : 'network'}-${direction}` : state.plot;
  const initial = !state.viewports.has(plot);
  const camera = state.viewports.get(plot) || { scale: 1,
    x: direction === 'vertical' ? 0.5 : 0, y: direction === 'horizontal' ? 0.5 : 0 };
  state.viewports.set(plot, camera);
  const stage = node('div', 'traversal-stage', svg);
  const viewport = node('div', 'graph-scroll traversal-viewport', stage);
  viewport.tabIndex = 0;
  viewport.setAttribute('role', 'region');
  viewport.setAttribute('aria-label', 'Graph viewport');
  const graph = node('div', 'traversal-canvas', viewport);
  const scaleLabel = node('output', 'muted');
  scaleLabel.setAttribute('aria-label', 'Graph zoom');
  const zoomOut = button('Zoom out', () => zoom(camera.scale / 1.25));
  const zoomIn = button('Zoom in', () => zoom(camera.scale * 1.25));
  const fitScale = () => Math.min(viewport.clientWidth / width, viewport.clientHeight / height);
  const fit = button('Fit graph', () => zoom(fitScale(), 0.5, 0.5));
  const reset = button('Reset zoom', () => zoom(1, 0.5, 0.5));
  const tools = node('div', 'graph-controls traversal-camera-controls');
  tools.append(zoomOut, scaleLabel, zoomIn, fit, reset);
  const limit = value => Math.max(0, Math.min(1, value));
  const minScale = () => Math.min(0.05, fitScale() || 0.05);
  const maxScale = 4;
  const measure = () => {
    const plot = stage.getBoundingClientRect();
    const frame = viewport.getBoundingClientRect();
    return { x: (frame.left + viewport.clientLeft - plot.left) / plot.width,
      y: (frame.top + viewport.clientTop - plot.top) / plot.height,
      width: viewport.clientWidth / plot.width, height: viewport.clientHeight / plot.height };
  };
  const sync = () => {
    if (!viewport.isConnected || !viewport.clientWidth) return;
    const visible = measure();
    camera.x = limit(visible.x + visible.width / 2);
    camera.y = limit(visible.y + visible.height / 2);
    overview?.update(visible);
  };
  const position = (x, y, anchorX = 0.5, anchorY = 0.5) => {
    const current = measure();
    viewport.scrollLeft += (x - current.x - anchorX * current.width) * width * camera.scale;
    viewport.scrollTop += (y - current.y - anchorY * current.height) * height * camera.scale;
    sync();
  };
  const resize = scale => {
    camera.scale = Math.min(maxScale, Math.max(minScale(), scale));
    stage.style.width = `${width * camera.scale}px`;
    stage.style.height = `${height * camera.scale}px`;
    scaleLabel.value = `${Math.round(camera.scale * 100)}%`;
    zoomOut.disabled = camera.scale === minScale();
    zoomIn.disabled = camera.scale === maxScale;
  };
  const zoom = (scale, x = camera.x, y = camera.y, anchorX = 0.5, anchorY = 0.5) => {
    resize(scale);
    position(x, y, anchorX, anchorY);
  };
  const overview = networkView ? traversalMinimap(svg, position, measure, networkView) : null;
  if (overview) {
    const [label, checkbox] = settingCheckbox('Minimap', state.showMinimap);
    overview.element.toggleAttribute('hidden', !checkbox.checked);
    checkbox.addEventListener('change', () => {
      state.showMinimap = checkbox.checked;
      overview.element.toggleAttribute('hidden', !checkbox.checked);
      if (checkbox.checked) sync();
    });
    tools.append(label);
    graph.append(overview.element);
  }
  viewport.addEventListener('wheel', event => {
    if (!(event.ctrlKey || event.metaKey)) return;
    event.preventDefault();
    const frame = viewport.getBoundingClientRect();
    const anchorX = limit((event.clientX - frame.left - viewport.clientLeft) / viewport.clientWidth);
    const anchorY = limit((event.clientY - frame.top - viewport.clientTop) / viewport.clientHeight);
    const current = measure();
    zoom(camera.scale * (event.deltaY < 0 ? 1.1 : 1 / 1.1),
      current.x + current.width * anchorX, current.y + current.height * anchorY, anchorX, anchorY);
  }, { passive: false });
  let drag;
  viewport.addEventListener('pointerdown', event => {
    if (event.button !== 0 || event.pointerType !== 'mouse' || event.target.closest('svg [role="button"]')) return;
    if (event.target === viewport) return;
    event.preventDefault();
    viewport.setPointerCapture(event.pointerId);
    viewport.classList.add('panning');
    drag = { x: event.clientX + viewport.scrollLeft, y: event.clientY + viewport.scrollTop };
  });
  viewport.addEventListener('pointermove', event => {
    if (!drag) return;
    viewport.scrollLeft = drag.x - event.clientX;
    viewport.scrollTop = drag.y - event.clientY;
    sync();
  });
  viewport.addEventListener('lostpointercapture', () => {
    drag = null;
    viewport.classList.remove('panning');
  });
  viewport.addEventListener('scroll', sync);
  resize(camera.scale);
  requestAnimationFrame(() => {
    if (!viewport.isConnected) return;
    if (focused && initial) zoom(Math.max(0.65, Math.min(1, fitScale())), 0.5, 0.5);
    else position(camera.x, camera.y);
    if (!overview) return;
    const layout = new ResizeObserver(() => {
      if (viewport.isConnected) sync();
      else layout.disconnect();
    });
    layout.observe(viewport);
  });
  const result = node('div');
  result.append(tools, graph);
  return result;
}

function traversalMinimap(plot, center, measure, view) {
  const { width, height } = plot.viewBox.baseVal;
  const map = svgNode('svg', { class: 'sankey-minimap', viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: 'none', tabindex: 0, role: 'group', 'aria-label': view === 'sankey' ? 'Sankey minimap' : 'Contribution Tree minimap' });
  for (const edge of plot.querySelectorAll('.network-edge')) {
    const impact = edge.getAttribute('data-path-impact');
    map.append(svgNode('path', { d: edge.getAttribute('d'), class: edge.getAttribute('class'),
      ...(impact ? { 'data-path-impact': impact, stroke: edge.getAttribute('stroke') } : {}),
      'vector-effect': 'non-scaling-stroke' }));
  }
  for (const card of plot.querySelectorAll('.network-card')) {
    const box = card.querySelector('rect');
    map.append(svgNode('rect', { transform: card.getAttribute('transform'), width: box.getAttribute('width'),
      height: box.getAttribute('height'), class: 'minimap-process' }));
  }
  const frame = svgNode('rect', { class: 'minimap-frame', 'vector-effect': 'non-scaling-stroke' });
  map.append(frame);
  const pan = event => {
    const bounds = map.getBoundingClientRect();
    center((event.clientX - bounds.left) / bounds.width, (event.clientY - bounds.top) / bounds.height);
  };
  map.addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    map.setPointerCapture(event.pointerId);
    pan(event);
  });
  map.addEventListener('pointermove', event => {
    if (map.hasPointerCapture(event.pointerId)) pan(event);
  });
  map.addEventListener('keydown', event => {
    const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
    if (!step) return;
    event.preventDefault();
    const visible = measure();
    center(visible.x + visible.width * (0.5 + step[0] / 4), visible.y + visible.height * (0.5 + step[1] / 4));
  });
  const update = visible => {
    const left = Math.max(0, visible.x);
    const top = Math.max(0, visible.y);
    frame.setAttribute('x', left * width);
    frame.setAttribute('y', top * height);
    frame.setAttribute('width', Math.max(0, Math.min(visible.x + visible.width, 1) - left) * width);
    frame.setAttribute('height', Math.max(0, Math.min(visible.y + visible.height, 1) - top) * height);
  };
  return { element: map, update };
}

function contributionDiagram(segments, selected, select, mode, fill) {
  if (mode === 'partition' || mode === 'horizontal') return partitionDiagram(segments, selected, select, mode, fill);
  const width = 720;
  const height = 455;
  const svg = svgNode('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'group',
    'aria-label': mode === 'sunburst' ? 'Contribution sunburst' : 'Contribution treemap' });
  const paint = (segment, shape) => {
    const identifier = segment.click_uid;
    const active = identifier === selected;
    const label = segment.label || segment.process || 'Reference flow';
    const block = svgNode('g', { role: 'button', tabindex: 0, 'aria-label': label, 'aria-pressed': String(active) });
    block.append(svgNode('title', {}, segment.tooltip || label), shape);
    shape.setAttribute('fill', fill(segment));
    shape.setAttribute('data-direct-impact', traversalImpact(segment.direct_emissions_score));
    shape.setAttribute('stroke', `var(${active ? '--accent' : '--edge'})`);
    if (active) shape.setAttribute('stroke-width', '2');
    block.addEventListener('click', () => select(identifier));
    block.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        select(identifier);
      }
    });
    svg.append(block);
    return block;
  };
  if (mode === 'sunburst') {
    const levels = Math.max(...segments.map(segment => segment.tier), 1) + 1;
    const ring = (height / 2 - 12) / levels;
    const arc = d3.arc().startAngle(segment => segment.x0 * Math.PI * 2).endAngle(segment => segment.x1 * Math.PI * 2)
      .innerRadius(segment => segment.tier * ring).outerRadius(segment => (segment.tier + 1) * ring);
    for (const segment of segments) {
      if (segment.x1 <= segment.x0) continue;
      paint(segment, svgNode('path', { d: arc(segment), transform: `translate(${width / 2},${height / 2})` }));
    }
    return svg;
  }
  const wrapped = segments.map(segment => ({ segment, children: [], weight: segment.x1 - segment.x0 }));
  const tiers = d3.group(wrapped, item => item.segment.tier);
  const roots = [];
  for (const item of wrapped) {
    const { x0, x1, tier } = item.segment;
    const parent = (tiers.get(tier - 1) || []).find(candidate => candidate.segment.x0 <= x0 + 1e-6 && candidate.segment.x1 >= x1 - 1e-6);
    if (parent) parent.children.push(item);
    else roots.push(item);
  }
  for (const item of wrapped) {
    if (!item.children.length) continue;
    const remainder = item.weight - d3.sum(item.children, child => child.weight);
    if (remainder > 1e-6) item.children.push({ segment: item.segment, children: [], weight: remainder });
  }
  const hierarchy = d3.hierarchy({ children: roots }).sum(item => item.children.length ? 0 : Math.max(0, item.weight));
  d3.treemap().size([width - 4, height - 4]).paddingOuter(2).paddingInner(3)
    .paddingTop(item => item.depth ? 19 : 2)(hierarchy);
  for (const item of hierarchy.descendants().slice(1)) {
    const width = item.x1 - item.x0;
    const height = item.y1 - item.y0;
    if (width < 2 || height < 2) continue;
    const segment = item.data.segment;
    const cell = paint(segment, svgNode('rect', { x: item.x0 + 2, y: item.y0 + 2, width, height, rx: 3 }));
    if (width > 45 && height > 16) cell.append(svgNode('text', { x: item.x0 + 6, y: item.y0 + 15,
      fill: 'var(--ink)', 'font-size': 11, 'pointer-events': 'none' }, (segment.label || segment.process || '').slice(0, Math.floor(width / 6))));
  }
  return svg;
}

function partitionDiagram(segments, selected, select, mode, fill) {
  const total = Math.max(...segments.map(segment => segment.x1), 1);
  const levels = Math.max(...segments.map(segment => segment.tier), 1);
  const horizontal = mode === 'horizontal';
  const width = horizontal ? Math.max(550, (levels + 1) * 110) : 740;
  const height = horizontal ? 380 : (levels + 2) * 41;
  const svg = svgNode('svg', { width, height, viewBox: `0 0 ${width} ${height}`, 'aria-label': 'Contribution path partition', role: 'group' });
  for (const segment of segments) {
    const identifier = segment.click_uid;
    const start = segment.x0 / total * (horizontal ? height - 24 : width - 24);
    const length = (segment.x1 - segment.x0) / total * (horizontal ? height - 24 : width - 24);
    if (length < 1) continue;
    const x = 12 + (horizontal ? segment.tier * 110 : start);
    const y = 12 + (horizontal ? start : segment.tier * 41);
    const block = svgNode('g', { role: 'button', tabindex: 0, 'aria-label': segment.label || segment.process, 'aria-pressed': String(identifier === selected) });
    const active = identifier === selected;
    block.append(svgNode('title', {}, segment.tooltip), svgNode('rect', { x, y, width: horizontal ? 108 : length,
      height: horizontal ? length : 39, rx: 4, fill: fill(segment), 'data-direct-impact': traversalImpact(segment.direct_emissions_score),
      stroke: `var(${active ? '--accent' : '--edge'})`, 'stroke-width': active ? 2 : 1 }));
    if (length > 60) block.append(svgNode('text', { x: x + 5, y: y + 19, fill: 'var(--ink)', 'font-size': 12 }, (segment.label || segment.process || '').slice(0, horizontal ? 14 : Math.floor(length / 7))));
    block.addEventListener('click', () => select(identifier));
    block.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(identifier); }
    });
    svg.append(block);
  }
  return svg;
}

function traversalImpact(score) {
  return score < 0 ? 'benefit' : score > 0 ? 'impact' : 'neutral';
}

function traversalFills(total) {
  return item => {
    if (item.color_key) return `hsl(${traversalHue(item.color_key)} 52% var(--traversal-category-lightness))`;
    const score = item.direct_emissions_score;
    if (!score) return 'var(--surface)';
    const share = total ? Math.abs(score / total) : 0;
    const intensity = Math.min(1, Math.max(0, (Math.log10(share) + 2) / 2));
    const color = `var(--traversal-direct-${traversalImpact(score)})`;
    return `color-mix(in srgb, var(--surface), ${color} ${24 + 32 * intensity}%)`;
  };
}

function traversalLegend(direct, paths) {
  const legend = node('div', 'traversal-legend');
  legend.setAttribute('aria-label', 'Graph colors');
  const add = (label, color, path = false) => {
    const swatch = node('span', path ? 'traversal-swatch ribbon' : 'traversal-swatch');
    swatch.style.backgroundColor = color;
    swatch.setAttribute('aria-hidden', 'true');
    const entry = node('span', '', swatch);
    entry.append(label);
    legend.append(entry);
  };
  if (direct) {
    add('Direct impact', 'var(--traversal-direct-impact)');
    add('Avoided direct impact', 'var(--traversal-direct-benefit)');
    add('No direct impact', 'var(--surface)');
  }
  if (paths) {
    add('Path impact', 'var(--traversal-path-impact)', true);
    add('Avoided path impact', 'var(--traversal-path-benefit)', true);
  }
  return legend;
}

function traversalHue(group) {
  return [...String(group)].reduce((seed, char) => (31 * seed + char.codePointAt(0)) % 360, 0);
}

function traversalColor(group) {
  return `hsl(${traversalHue(group)} 52% ${root.dataset.theme === 'dark' ? 34 : 78}%)`;
}

function plotSeriesColor(index) {
  const hue = (index * 0.618033988749895 % 1) * 360;
  return `var(--plot-series-${index}, hsl(${hue} 72.527% 56.32%))`;
}

function contributionPanel(source, previewCase, redraw) {
  const result = source.scores[previewCase];
  const rows = result.contributions;
  const chooser = node('label', 'result-select', 'Result ');
  const select = node('select');
  select.replaceChildren(...source.scores.map((score, index) =>
    new Option([score.category, score.referenceFlow, score.scenario].filter(Boolean).join(' · '), index)));
  select.selectedIndex = previewCase;
  select.addEventListener('change', () => redraw(select.selectedIndex));
  chooser.append(select);
  const content = node('div', 'contribution-content');
  content.append(node('p', 'muted', rows.length < result.contributionCount ?
    `Showing the ${rows.length} largest process contributions by absolute impact.` :
    `${rows.length} ${rows.length === 1 ? 'process contributes' : 'processes contribute'} to this result.`));
  if (!rows.length) return panel('Process contributions', content, chooser);

  const layout = node('div', 'contribution-layout');
  const left = 195;
  const right = 548;
  const plotWidth = 640;
  const rowHeight = 37;
  const marginTop = 52;
  const height = marginTop + rows.length * rowHeight + 32;
  const chart = svgNode('svg', { viewBox: `0 0 ${plotWidth} ${height}`, class: 'contribution-chart',
    role: 'group', 'aria-label': 'Process contribution chart' });
  const unit = result.unit || 'Impact';
  const format = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 5 });
  const min = Math.min(0, ...rows.map(row => row.impact));
  const max = Math.max(0, ...rows.map(row => row.impact));
  const position = impact => left + (right - left) * (impact - min) / (max - min);
  const zero = position(0);
  chart.append(
    svgNode('rect', { width: plotWidth, height, fill: 'var(--surface)' }),
    svgNode('text', { x: 8, y: 23, class: 'chart-heading', fill: 'var(--ink)' }, result.category),
    svgNode('text', { x: right, y: 23, 'text-anchor': 'end', class: 'chart-value', fill: 'var(--muted)' }, unit),
    svgNode('line', { x1: zero, y1: marginTop - 14, x2: zero, y2: height - 23, stroke: 'var(--edge)' }),
    svgNode('text', { x: zero, y: height - 7, 'text-anchor': 'middle', fill: 'var(--muted)', class: 'chart-value' }, '0'),
  );
  const list = node('div', 'contribution-list');
  const open = button('Open Activity Details', () => openActivity(rows[active].id), 'primary-button');
  let active = 0;
  const options = [];
  const bars = [];
  const activate = index => {
    active = index;
    bars.forEach((bar, i) => bar.setAttribute('aria-pressed', String(i === index)));
    options.forEach((option, i) => option.setAttribute('aria-pressed', String(i === index)));
    open.setAttribute('aria-label', `Open Activity Details for ${rows[index].name}`);
  };
  rows.forEach((row, index) => {
    const y = marginTop + rowHeight * index;
    const x = position(row.impact);
    const impact = format.format(row.impact);
    const group = svgNode('g', { role: 'button', tabindex: '0', class: 'chart-row', 'aria-label': `${row.name}: ${impact} ${unit}` });
    const name = row.name.length > 25 ? `${row.name.slice(0, 24)}…` : row.name;
    group.append(
      svgNode('title', {}, `${row.name}: ${impact} ${unit}`),
      svgNode('rect', { class: 'chart-selection', x: 0, y: y - 15, width: plotWidth, height: rowHeight - 2, rx: 6 }),
      svgNode('text', { x: 8, y: y + 7, class: 'chart-value', fill: 'var(--ink)' }, name),
      svgNode('rect', { x: Math.min(x, zero), y: y - 8, width: Math.max(2, Math.abs(x - zero)), height: 23,
        rx: 4, fill: row.impact < 0 ? 'var(--negative-bar)' : 'var(--positive-bar)' }),
      svgNode('text', { x: right + 9, y: y + 7, class: 'chart-value', fill: 'var(--ink)' }, impact),
    );
    group.addEventListener('click', () => activate(index));
    group.addEventListener('keydown', event => {
      if (event.key === ' ' || event.key === 'Enter') {
        event.preventDefault();
        activate(index);
      }
    });
    bars.push(group);
    chart.append(group);
    const option = button('', () => activate(index), 'contribution-option');
    option.append(node('span', '', row.name), node('span', 'numeric', impact));
    options.push(option);
    list.append(option);
  });
  activate(0);
  layout.append(chart, list);
  const actions = node('div', 'contribution-actions', open);
  actions.append(plotExports(`${safeFilename(source.setup)}-contributions`, chart,
    '.chart-heading {font-weight:700} .chart-selection {fill:transparent} .chart-row[aria-pressed=true] .chart-selection {fill:var(--active)}'));
  content.append(layout, actions);
  return panel('Process contributions', content, chooser);
}

async function runSetup(name, control, version, mode = 'standard') {
  const origin = projectContext();
  const sequence = viewSequence;
  const label = control.textContent;
  control.disabled = true;
  control.textContent = 'Running…';
  showMessage(`Running ${name}…`);
  try {
    let job = await request('calculation', { ...origin, setup: name, mode, version });
    while (job.state === 'running') {
      await new Promise(resolve => setTimeout(resolve, 500));
      job = await request(`job?id=${encodeURIComponent(job.id)}`);
    }
    if (project.revision !== origin.revision || viewSequence !== sequence) return;
    if (job.state === 'complete') presentCalculation(job.result, job.id, 'process');
    else if (job.state === 'failed') showMessage(job.error, true);
    else showMessage('Calculation cancelled.');
  } catch (error) {
    if (project.revision === origin.revision) showMessage(error.message, true);
  } finally {
    control.disabled = false;
    control.textContent = label;
  }
}

function useCalculation(result, job) {
  if (!calculations.has(job)) {
    const runs = [...calculations.values()].filter(item => item.setup === result.setup).map(item => item.runNumber);
    const runNumber = Math.max(0, ...runs) + 1;
    const saved = sessionStorage.getItem(`result-case:${job}`);
    const selectedScore = validResultCase(result, saved) ? Number(saved) : 0;
    calculations.set(job, { ...result, job, selectedScore, runNumber,
      caseHistory: { values: [selectedScore], index: 0 }, selections: new Map() });
  }
  calculation = calculations.get(job);
}

function presentCalculation(result, job, section = 'scores') {
  useCalculation(result, job);
  resultSections.get(section)[1]();
  showMessage('');
}

async function openSensitivityJob(details) {
  const sequence = ++viewSequence;
  const provenance = details.result.provenance;
  if (provenance) {
    try {
      const source = await request(`job?id=${encodeURIComponent(provenance.sourceJob)}`);
      if (sequence !== viewSequence) return;
      const score = source.result?.scores?.[provenance.case];
      if (source.project === project.project && score && sameSimulationCase(score, provenance, provenance.scenario)) {
        useCalculation(source.result, source.id);
        setResultCase(calculation, provenance.case);
        return openSensitivity(provenance.simulation, details);
      }
    } catch (error) {
      if (sequence !== viewSequence) return;
      showMessage('Open the original calculation run to follow this report’s sources.', true);
    }
  }
  currentView = 'results';
  markNavigation('results');
  history.replaceState(null, '', `?${new URLSearchParams({ result: details.id, project: details.project })}`);
  rememberOpenView('Results', details.id, `Sensitivity Analysis · ${details.result.setup}`,
    () => openSensitivityJob(details), 'jobs');
  view.replaceChildren(heading('Global sensitivity analysis', details.result.setup,
    { label: 'Jobs', action: () => navigate('jobs') }), sensitivityResults(details));
  view.setAttribute('aria-busy', 'false');
}

async function openResultAddress(id, section, caseAddress, analysisAddress) {
  const sequence = ++viewSequence;
  try {
    const details = await request(`job?id=${encodeURIComponent(id)}`);
    if (sequence !== viewSequence) return;
    if (details.state !== 'complete' || details.project !== project.project) {
      throw new Error('Open this result from Jobs in its originating Project.');
    }
    if (details.kind === 'gsa') return openSensitivityJob(details);
    if (details.kind !== 'calculation') throw new Error('Open this result from Jobs.');
    useCalculation(details.result, id);
    const source = calculation;
    const missingCase = caseAddress !== null && !setResultCase(source, caseAddress);
    if (section === 'sensitivity' && analysisAddress && !missingCase) {
      const report = await request(`job?id=${encodeURIComponent(analysisAddress)}`).catch(() => null);
      if (sequence !== viewSequence) return;
      const provenance = report?.result?.provenance;
      if (report?.state === 'complete' && provenance?.sourceJob === source.job && provenance.case === source.selectedScore) {
        return openSensitivity(provenance.simulation, report);
      }
      openSensitivity();
      showMessage('That sensitivity report is unavailable for this Result case.', true);
      return;
    }
    const [, open] = resultSections.get(section) || resultSections.get('scores');
    open();
    if (missingCase) showMessage('That Result case is unavailable. Choose another case in this calculation run.', true);
  } catch (error) {
    if (sequence !== viewSequence) return;
    navigate('jobs');
    showMessage(error.message, true);
  }
}

async function refreshJobs(sequence) {
  try {
    const { jobs } = await request('jobs');
    if (sequence !== viewSequence || currentView !== 'jobs') return;
    const activeProjectPublishing = jobs.some(job => job.project === project.project && job.cancellable === false);
    const names = { running: 'Running', complete: 'Complete', failed: 'Failed', cancelled: 'Cancelled' };
    const rows = jobs.map(job => {
      let action = '';
      if (job.state === 'running') {
        action = node('div', 'job-actions');
        if (job.progress) action.append(node('p', 'muted', job.progress));
        if (job.cancellable !== false) {
          action.append(button(job.kind === 'traversal' ? 'Stop traversal' : 'Cancel job', async () => {
            try {
              await request('job/cancel', { id: job.id });
              await refreshJobs(sequence);
            } catch (error) { showMessage(error.message, true); }
          }));
        }
      } else if (job.state === 'complete' && job.kind === 'project-restore') {
        if (job.restoredProject) action = `Restored ${job.restoredProject}`;
        else if (!activeProjectPublishing && job.project === project.project) {
          action = button('Review Project restore', () => navigate('project-restore', { job }));
        }
      } else if (!activeProjectPublishing && job.state === 'complete' && job.project === project.project &&
          ['inventory-export', 'project-backup'].includes(job.kind)) {
        const backup = job.kind === 'project-backup';
        action = button(backup ? 'Download Project backup' : 'Download inventory', async event => {
          const control = event.currentTarget;
          const context = projectContext();
          control.disabled = true;
          try {
            const result = backup ? null : (await request(`job?id=${encodeURIComponent(job.id)}`)).result;
            const query = new URLSearchParams({ ...context, id: job.id });
            const route = backup ? 'project/backup/file' : 'database/export/job-file';
            const response = await fetch(`/api/${route}?${query}`, { headers: { Authorization: `Bearer ${token}` } });
            if (!response.ok) await readResponse(response);
            const filename = backup ? `${safeFilename(job.project)}.tar.gz` :
              result.databases.length === 1 ? `${safeFilename(result.databases[0])}.${result.format}` : 'inventories.zip';
            downloadBlob(filename, await response.blob());
          } catch (error) { showMessage(error.message, true); }
          finally { control.disabled = false; }
        });
      } else if (!activeProjectPublishing && job.state === 'complete' && job.project === project.project && job.inventoryAction !== 'discarded') {
        const label = job.inventoryAction === 'review' ? 'Open inventory review' :
          job.kind === 'ecoinvent' || job.inventoryAction === 'install' ? 'Open database' : job.kind === 'traversal' ? 'Open graph' : 'Open results';
        action = button(label, async () => {
          try {
            const details = await request(`job?id=${encodeURIComponent(job.id)}`);
            if (sequence !== viewSequence) return;
            if (job.inventoryAction === 'review') {
              const query = new URLSearchParams({ ...projectContext(), id: details.result.importId });
              const importDraft = await request(`database/import/staged?${query}`);
              if (sequence === viewSequence) navigate('database-manager', { importDraft });
            } else if (job.kind === 'ecoinvent' || job.inventoryAction === 'install') {
              project = await request('project');
              if (sequence === viewSequence) openDatabase(details.result.database);
            } else if (job.kind === 'traversal' || job.kind === 'montecarlo') {
              const source = await request(`job?id=${encodeURIComponent(details.result.sourceJob)}`);
              if (sequence === viewSequence) {
                useCalculation(source.result, source.id);
                if (job.kind === 'traversal') openTraversal(details.result.view, { ...details.result, job: details.id });
                else openMonteCarlo(details);
              }
            } else if (job.kind === 'workspace') {
              if (details.result.workspace === 'CLIC' && details.result.receipt) {
                openClic(details);
              } else if (details.result.output && (details.result.results || details.result.tables)) {
                await openSavedReport(details.result.output, true);
              } else {
                workspacePage(details.setup, details.project);
                view.prepend(button('Back to Jobs', () => navigate('jobs'), 'text-button'));
                view.append(renderWorkspaceJob(details));
              }
            } else if (job.kind === 'gsa') {
              openSensitivityJob(details);
            } else presentCalculation(details.result, details.id);
          } catch (error) { showMessage(error.message, true); }
        });
        if (job.impactReview) {
          const review = button('Review impact categories', async () => {
            try {
              const releaseReview = await request('ecoinvent/impact-review', { ...projectContext(), job: job.id });
              const refreshed = await request('project');
              if (sequence !== viewSequence) return;
              project = refreshed;
              navigate('impact-files', { releaseReview });
            } catch (error) { showMessage(error.message, true); }
          });
          action = node('div', 'row-actions', action);
          action.append(review);
        }
      }
      return [job.setup, job.project, job.partial ? 'Partial result' : names[job.state], job.error || action];
    });
    const contents = rows.length ? table(['Job', 'Project', 'Status', 'Details'], rows) :
      node('p', 'empty', 'No jobs have started in this session.');
    for (const row of contents.querySelectorAll('tbody tr')) row.cells[2].classList.add('nowrap');
    const list = panel('Local jobs', contents);
    view.querySelector('.panel')?.remove();
    view.append(list);
    view.setAttribute('aria-busy', 'false');
  } catch (error) {
    if (sequence === viewSequence) showMessage(error.message, true);
  }
}

setInterval(() => {
  if (currentView === 'jobs' && !view.querySelector('.panel :focus')) refreshJobs(viewSequence);
}, 1500);

document.querySelector('#quit').addEventListener('click', async () => {
  if (!canLeaveView()) return;
  try {
    try {
      await request('quit', {});
    } catch (error) {
      if (error.code !== 'jobs-running') throw error;
      if (!window.confirm(error.message)) return;
      await request('quit', { confirmed: true });
    }
    currentView = 'closed';
    viewSequence += 1;
    project = undefined;
    clearOpenViews();
    dismissUpdateNotice();
    projectSelect.disabled = true;
    view.replaceChildren(heading('Activity Hub stopped', 'Use your launcher to open Activity Hub again.'));
    showMessage('');
  } catch (error) {
    showMessage(error.message, true);
  }
});

function forgetRemovedProjectViews(state) {
  const databases = new Set(state.databases.map(db => db.name));
  const setups = new Set(state.setups);
  let closedSetup = false;
  for (const [key, entry] of openViews) {
    if (entry.database && !databases.has(entry.database)) forgetOpenView('Activity', entry.activityId);
    const [kind, name] = JSON.parse(key);
    if (kind === 'Setup' && !setups.has(name)) {
      closedSetup ||= visibleOpenView === key;
      forgetOpenView(kind, name);
    }
  }
  return closedSetup;
}

function updateProjectSelector() {
  const search = project.projects.length > projectSelectLimit;
  projectLabel.hidden = projectSelect.hidden = search;
  if (search) {
    if (!projectSearch) {
      const input = node('input');
      input.type = 'search';
      const field = projectNameSuggestions('Project', input, name => changeProject(name, input));
      input.addEventListener('blur', () => { input.value = project.project; });
      projectSelect.after(field);
      projectSearch = { field, input };
    }
    projectSelect.replaceChildren();
    projectSearch.field.hidden = false;
    projectSearch.input.value = project.project;
  } else {
    if (projectSearch) projectSearch.field.hidden = true;
    projectSelect.replaceChildren(...project.projects.map(name => new Option(name, name)));
    projectSelect.value = project.project;
    projectSelect.disabled = false;
  }
}

function setProject(state, restore = false) {
  restore ||= pendingProjectView === location.search;
  pendingProjectView = undefined;
  const changed = project?.revision !== state.revision;
  if (project && changed) {
    clearDraft();
    clearOpenViews();
    modelPaneSequence += 1;
    modelPaneProject = undefined;
    modelPaneBody.replaceChildren();
    restoreStartupPages();
    setHubReference();
    sampleViews.clear();
    if (currentView === 'results') currentView = 'setups';
    else if (currentView === 'outputs') currentView = 'overview';
  } else forgetRemovedProjectViews(state);
  project = state;
  if (changed) {
    ++outputsPaneSequence;
    outputsPaneBody.replaceChildren();
    renderPaneLayout('outputs');
    if (paneLayout.outputs.open && !paneLayout.outputs.collapsed) openOutputs();
  }
  updateProjectSelector();
  document.title = `${project.project} · Activity Hub`;
  if (restore) {
    const params = new URLSearchParams(location.search);
    const workspace = params.get('workspace');
    const addressProject = params.get('project');
    if (addressProject && addressProject !== project.project) {
      pendingProjectView = location.search;
      ++viewSequence;
      currentView = params.has('report') ? 'outputs' : Object.hasOwn(workspacePages, workspace) ? 'workspaces' : 'overview';
      markNavigation(currentView);
      view.replaceChildren(heading('Project required', project.project),
        node('p', 'muted', `This view belongs to ${addressProject}. Select that Project to open it.`));
      view.setAttribute('aria-busy', 'false');
      return;
    }
    if (params.has('report') && addressProject) return openSavedReport(params.get('report'));
    if (Object.hasOwn(workspacePages, workspace)) return workspacePages[workspace](params);
    if (params.has('activity')) return openActivity(params.get('activity'), undefined, { section: params.get('section') });
    if (params.has('setup')) return openSetup(params.get('setup'));
    if (params.has('category')) {
      try {
        const category = JSON.parse(params.get('category'));
        if (Array.isArray(category) && category.length && category.every(part => typeof part === 'string')) return openCategory(category);
      } catch (error) { if (!(error instanceof SyntaxError)) throw error; }
      return navigate('categories');
    }
    if (params.has('result')) return openResultAddress(params.get('result'), params.get('section'), params.get('case'), params.get('analysis'));
    if (params.has('database')) return openDatabase(params.get('database'));
    if (params.has('search')) return openDatabase(null);
    const page = params.get('view');
    if (page === 'workspaces' || page === 'activity-browser') return navigate(page);
  }
  if (currentView === 'outputs') {
    navigate('overview');
    return showProjectOutputs();
  }
  navigate(currentView);
}

async function syncProject() {
  if (!project) return;
  try {
    const state = await request('project');
    if (state.revision > project.revision) {
      const sameProject = state.project === project.project;
      setProject(state);
      showMessage(sameProject ? 'Project reloaded.' : `Project changed to ${state.project}.`);
    } else if (state.revision === project.revision) {
      const projectListChanged = state.projects.join('\n') !== project.projects.join('\n');
      const closedSetup = forgetRemovedProjectViews(state);
      project = state;
      if (closedSetup && currentView === 'setups') return navigate('setups');
      if (projectListChanged) {
        updateProjectSelector();
        if (currentView === 'projects') navigate('projects');
      }
      for (const field of view.querySelectorAll('select[data-project-choices]')) updateProjectChoices(field);
    }
  } catch (error) {
    showMessage(error.message, true);
  }
}

projectChannel.addEventListener('message', syncProject);
window.addEventListener('focus', syncProject);
window.addEventListener('pagehide', event => {
  if (drafts.size && !event.persisted) {
    request('project/draft', { ...projectContext(), tab, dirty: false }, true).catch(() => {});
  }
});

nav.addEventListener('click', event => {
  const target = event.target.closest('[data-view], [data-workspace]');
  if (!target || !project) return;
  const workspace = target.dataset.workspace;
  if (workspace) {
    if (canLeaveView()) workspacePages[workspace]();
  } else if (target.dataset.view === 'activity-browser') openActivityBrowser();
  else navigate(target.dataset.view);
});
projectActions.addEventListener('click', event => {
  if (event.target === moreProjectActions) {
    const open = moreProjectActions.getAttribute('aria-expanded') === 'true';
    moreProjectActions.setAttribute('aria-expanded', String(!open));
    return;
  }
  const target = event.target.closest('[data-view]');
  if (target && project) navigate(target.dataset.view);
  if (secondaryProjectActions.contains(event.target)) dismissProjectActions(true);
});
function dismissProjectActions(restoreFocus = false) {
  if (moreProjectActions.getAttribute('aria-expanded') !== 'true') return;
  moreProjectActions.setAttribute('aria-expanded', 'false');
  if (restoreFocus) moreProjectActions.focus();
}
projectActions.addEventListener('keydown', event => {
  if (event.key === 'Escape' && moreProjectActions.getAttribute('aria-expanded') === 'true') {
    event.preventDefault();
    dismissProjectActions(true);
  }
});
projectActions.addEventListener('focusout', event => {
  if (event.relatedTarget && !projectActions.contains(event.relatedTarget)) dismissProjectActions();
});
document.addEventListener('pointerdown', event => {
  if (event.target !== moreProjectActions && !secondaryProjectActions.contains(event.target)) dismissProjectActions();
});
const browserButton = nav.querySelector('[data-view="activity-browser"]');
for (const target of [browserButton, modelPaneTabs.querySelector('[data-browse="setups"]')]) {
  enableSetupCreateDrop(target, openDroppedSetup);
}
for (const target of [browserButton, modelPaneTabs.querySelector('[data-browse="databases"]')]) {
  enableInventoryDrop(target, draft => {
    const sequence = viewSequence;
    navigate('databases');
    if (sequence !== viewSequence) reviewInventoryTransfer(draft, view.querySelector('.heading'));
  });
}
window.addEventListener('keydown', event => {
  if (!project || event.defaultPrevented || event.repeat || event.altKey) return;
  if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'f') {
    event.preventDefault();
    openDatabase(null).then(input => input?.focus());
  } else if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'm') {
    event.preventDefault();
    if (currentView !== 'metadata') navigate('metadata');
  } else if (event.key === 'F5' && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
    event.preventDefault();
    reloadProject();
  }
});
async function changeProject(nextProject, control) {
  control.disabled = true;
  try {
    const options = { ...projectContext(), name: nextProject };
    const state = await confirmProjectChange(discardDrafts => request('project', { ...options, discardDrafts }));
    if (state && state.revision > project.revision) updateAfterProjectAction(state);
  } catch (error) {
    if (error.code === 'project-changed') await syncProject();
    showMessage(error.message, true);
  } finally {
    control.value = project.project;
    control.disabled = false;
  }
}
projectSelect.addEventListener('change', () => changeProject(projectSelect.value, projectSelect));

function startupViewName(startup) {
  const firstPage = startup.shown_pages?.find(name => startupPages.has(name));
  return startup.web_view || startupPages.get(firstPage)?.[0] || 'overview';
}

Promise.all([request('project'), request('settings').catch(() => null)]).then(async ([state, settings]) => {
  let flowSettingsError;
  if (settings) {
    try { await migrateFlowColumns(settings.appearance); }
    catch (error) { flowSettingsError = error; }
    applyPreferences(settings);
    restoreStartupPages();
    currentView = startupViewName(settings.startup);
  }
  setProject(state, true);
  if (flowSettingsError) showMessage(flowSettingsError.message, true);
  showStartupUpdate();
}).catch(error => {
  view.replaceChildren(node('h1', '', 'Activity Hub'), node('p', 'muted', error.message));
  view.setAttribute('aria-busy', 'false');
});
