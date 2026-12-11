import { clicComparison } from './workspace-clic-comparison.js';

export function openClic({
  liveWorkspace, currentProjectIdentity, node, workspaceChoices, settingsField, settingCheckbox,
  workspaceField, projectChoice, button, openDatabase, table, panel, runAnalysis, request, projectContext,
  externalLink, inventoryReview, showMessage, openDatabaseManager,
}, initialReview) {
  const { page: workspace, restored } = liveWorkspace('CLIC', 'Inventory catalogue', 'clic');
  if (restored) {
    if (initialReview) workspace.dispatchEvent(new CustomEvent('clic-open-review', { detail: initialReview }));
    return;
  }
  const projectIdentity = currentProjectIdentity();
  const inProject = () => currentProjectIdentity() === projectIdentity;
  const form = node('form', 'project-form clic-search');
  const primary = node('div', 'clic-search-fields');
  const primaryFields = [['name', 'Dataset name'], ['author', 'Author'], ['project', 'CLIC project']];
  const otherFields = [['reference_product', 'Reference product'], ['location', 'Location'], ['unit', 'Unit'],
    ['keyword', 'Keyword'], ['classification_node', 'Classification code'], ['publication_year', 'Source publication year'],
    ['inventory_reference_year', 'Inventory reference year']];
  const searchFields = new Map(primaryFields.map(([key, label]) => [key, workspaceField(primary, label, '', 'search')]));
  const searchTools = node('div', 'clic-search-tools');
  const sort = workspaceChoices(searchTools, 'Sort results', [
    ['name_asc', 'Dataset name A–Z'], ['name_desc', 'Dataset name Z–A'], ['newest', 'Newest'], ['oldest', 'Oldest'],
  ]);
  const [licenseField, licenseFilter] = settingCheckbox('Exclude non-commercial licenses', false);
  searchTools.append(licenseField);
  form.append(primary, searchTools);
  const filterPanel = node('details', 'clic-column-filters', node('summary', '', 'More filters'));
  const filters = node('div', 'clic-extra-fields');
  for (const [key, label] of otherFields) searchFields.set(key, workspaceField(filters, label, '', 'search'));
  const resultFilters = node('div', 'clic-result-filters');
  filterPanel.append(filters, resultFilters);
  const columnFilters = new Map();
  const resultFields = [['name', 'Dataset name'], ['location', 'Location'], ['semantic_version', 'Version'], ['id', 'CLIC ID']];
  for (const [key, label] of resultFields) {
    const controls = node('div', 'clic-column-rule');
    const term = workspaceField(controls, `Filter by ${label}`);
    const exclude = workspaceChoices(controls, `${label} filter action`, [['include', 'Include'], ['exclude', 'Exclude']]);
    resultFilters.append(controls);
    columnFilters.set(key, [term, exclude]);
  }
  const searchButton = node('button', 'primary-button', 'Search catalogue');
  searchButton.type = 'submit';
  const stopSearch = node('button', 'quiet-button', 'Stop');
  stopSearch.type = 'button';
  stopSearch.disabled = true;
  stopSearch.hidden = true;
  const status = node('p', 'muted');
  status.setAttribute('aria-live', 'polite');
  const activeFilters = node('div', 'graph-controls clic-active-filters');
  activeFilters.setAttribute('aria-label', 'Applied catalogue filters');
  const catalogue = node('div');
  const versions = new Map();
  const versionsView = node('div', 'clic-selected');
  const preview = node('section', 'clic-preview');
  preview.setAttribute('aria-label', 'CLIC version preview');
  const selectionNotice = node('p', 'muted');
  selectionNotice.setAttribute('role', 'status');
  const selectionShortcut = button('Show selected versions', () => {
    const heading = versionsView.closest('section').querySelector('h2');
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: 'start' });
  });
  const availabilityStatus = node('p', 'muted');
  availabilityStatus.setAttribute('role', 'status');
  const availability = new Map();
  let draftReady = false;
  let saving = false;
  let checking = false;
  let searching = false;
  let draftSequence = 0;
  let refreshSequence = 0;
  let importedVersions = {};
  const describe = item => [item.name || item.dataset_slug || 'Dataset', item.semantic_version, `#${item.id}`].filter(Boolean).join(' · ');
  const license = item => item.selected_license_label || item.selected_license || 'License undisclosed';
  const eligible = item => item.downloads_available && !item.unavailable && !(licenseFilter.checked && item.noncommercial);
  let previewed;
  let editions = [];
  let previewSequence = 0;
  const setSelection = entries => {
    versions.clear();
    for (const item of entries) versions.set(item.id, item);
    for (const id of availability.keys()) if (!versions.has(id)) availability.delete(id);
  };
  const updateDraft = async (operation, payload = {}) => {
    if (!draftReady || saving || !inProject()) return null;
    const context = projectContext();
    ++draftSequence;
    saving = true;
    updateControls();
    try {
      const draft = await request('workspace/clic', { ...context, operation, ...payload });
      if (!inProject() || projectContext().revision !== context.revision) return null;
      setSelection(draft.versions);
      comparison.sync(draft.comparison);
      return draft;
    } catch (error) {
      if (inProject()) selectionNotice.textContent = error.message;
      return null;
    } finally {
      saving = false;
      redraw();
      updateControls();
      if (inProject() && projectContext().revision !== context.revision) refresh();
    }
  };
  const comparison = clicComparison({ node, button, table, runAnalysis, updateDraft, inProject });
  const select = async item => {
    if (!eligible(item)) return false;
    if (versions.has(item.id)) return true;
    const draft = await updateDraft('select-version', { version: item });
    if (!draft) return false;
    availability.set(item.id, item);
    updateControls();
    return true;
  };
  const renderPreview = item => {
    previewed = item;
    const details = node('div', 'clic-preview-body');
    details.tabIndex = 0;
    details.setAttribute('role', 'region');
    details.setAttribute('aria-label', 'Scrollable preview metadata');
    const tools = node('div', 'clic-preview-tools');
    const identity = [item.semantic_version, `CLIC ID ${item.id}`].filter(Boolean).join(' · ');
    tools.append(node('p', 'clic-preview-identity', identity));
    if (editions.some(edition => edition.id !== item.id)) {
      const choices = node('select');
      choices.append(...editions.map(edition => new Option(`${edition.semantic_version || 'Version'} · #${edition.id}`, String(edition.id))));
      choices.value = String(item.id);
      choices.addEventListener('change', () => {
        renderPreview(editions.find(edition => String(edition.id) === choices.value));
        preview.querySelector('select').focus();
      });
      tools.append(settingsField('Published version', choices));
    }
    const facts = node('dl', 'clic-preview-facts');
    for (const [name, value] of Object.entries({ License: license(item), ...item.catalogue_metadata })) {
      if (name === 'CLIC version') continue;
      facts.append(node('dt', '', name), node('dd', '', value));
    }
    const addVersion = button('Add version', () => select(item), 'primary-button');
    addVersion.dataset.clicPreviewAdd = '';
    addVersion.disabled = saving || !draftReady || !eligible(item) || versions.has(item.id);
    const close = button('×', () => { ++previewSequence; previewed = undefined; preview.replaceChildren(); }, 'quiet-button clic-preview-close');
    close.setAttribute('aria-label', 'Close preview');
    close.title = 'Close preview';
    const actions = node('div', 'clic-actions clic-preview-actions', addVersion);
    actions.append(comparison.add(item));
    tools.append(actions);
    if (item.description) details.append(node('p', 'clic-preview-description', item.description));
    details.append(facts);
    for (const database of importedVersions[item.id] || []) {
      details.append(button(`Open imported inventory ${database}`, () => openDatabase(database)));
    }
    if (!eligible(item)) details.append(node('p', 'clic-preview-notice', item.unavailable || (!item.downloads_available ?
      'This version is unavailable to download.' : 'This version is excluded by the license filter.')));
    const body = node('div');
    body.append(tools, details);
    preview.replaceChildren(panel(item.name || item.dataset_slug || 'Dataset preview', body, close));
    comparison.updateActions(preview, saving || !draftReady);
  };
  const inspect = (item, reveal = true) => {
    const sequence = ++previewSequence;
    editions = [item];
    renderPreview(item);
    if (reveal) preview.scrollIntoView({ block: 'nearest' });
    if (!item.dataset_slug || item.unavailable) return;
    const previewStatus = node('p', 'muted');
    previewStatus.setAttribute('role', 'status');
    const retry = button('Load published versions', () => inspect(item, false));
    const stopPreview = button('Stop preview', () => {});
    stopPreview.hidden = true;
    const controls = node('div', 'clic-actions clic-preview-loading', retry);
    controls.append(stopPreview, previewStatus);
    preview.append(controls);
    retry.hidden = true;
    runAnalysis('workspace/clic', { operation: 'dataset-versions', slug: item.dataset_slug }, previewStatus, retry, stopPreview, job => {
      if (previewSequence !== sequence || !inProject()) return;
      editions = job.result.versions;
      if (!editions.some(edition => edition.id === item.id)) editions = [...editions, item];
      renderPreview(editions.find(edition => edition.id === item.id));
    }).then(() => { retry.hidden = false; });
  };
  const checked = item => ({ ...item, ...availability.get(item.id) });
  const redraw = () => {
    const rows = [...versions.values()].map(saved => {
      const item = checked(saved);
      const remove = button('Remove', () => updateDraft('remove-version', { id: item.id }));
      remove.disabled = saving;
      const actions = node('div', 'clic-actions clic-row-actions', remove);
      actions.append(comparison.add(item));
      for (const database of importedVersions[item.id] || []) {
        const open = button('Open inventory', () => openDatabase(database));
        open.setAttribute('aria-label', `Open imported inventory ${database}`);
        open.title = database;
        actions.append(open);
      }
      const details = node('div', 'clic-selection-item', button(describe(item), () => inspect(item), 'text-button'));
      details.append(node('span', 'muted', license(item)));
      if (item.unavailable || item.check_error) details.append(node('span', 'clic-selection-issue', item.unavailable || item.check_error));
      return [details, actions];
    });
    const count = node('span', 'muted', `${rows.length} selected ${rows.length === 1 ? 'version' : 'versions'}`);
    selectionShortcut.textContent = `Selected versions (${rows.length})`;
    const clear = button('Clear selection', () => updateDraft('clear-selection'));
    clear.disabled = saving || !rows.length;
    const toolbar = node('div', 'clic-actions clic-selection-tools', count);
    toolbar.append(clear, recheck, stopCheck);
    const grid = rows.length ? table(['Selected version', 'Actions'], rows)
      : node('p', 'empty', 'Select one or more exact published versions.');
    grid.querySelector('table')?.setAttribute('aria-label', 'Selected CLIC versions');
    if (rows.length) grid.classList.add('clic-selection-scroll');
    versionsView.replaceChildren(toolbar, selectionNotice, availabilityStatus, grid);
  };
  const recheck = button('Check selected versions', async () => {
    if (!versions.size || checking || !inProject()) return;
    checking = true;
    updateControls();
    await runAnalysis('workspace/clic', { operation: 'check-versions', ids: [...versions.keys()] }, availabilityStatus, recheck, stopCheck, job => {
      for (const item of job.result.versions) if (versions.has(item.id)) availability.set(item.id, item);
      availabilityStatus.textContent = job.result.versions.some(item => item.check_error) ? 'Some versions could not be checked. Retry to verify availability.' : '';
      redraw();
    });
    checking = false;
    updateControls();
  });
  const stopCheck = button('Stop version check', () => {});
  stopCheck.hidden = true;
  let lastSearch;
  let lastPage;
  const applySearchForm = criteria => {
    for (const [key, control] of searchFields) control.value = criteria.fields[key] || '';
    for (const [key, [term, exclude]] of columnFilters) {
      const [value, inverted] = criteria.column_filters[key] || ['', false];
      term.value = value;
      exclude.value = inverted ? 'exclude' : 'include';
    }
    sort.value = criteria.sort;
    licenseFilter.checked = criteria.exclude_noncommercial;
  };
  const search = async (criteria, number = 1) => {
    if (!draftReady || saving || searching || !inProject()) return;
    lastSearch = criteria;
    renderFilters();
    if (number !== 1 && lastPage?.complete_set) return renderCatalogue(lastPage, number);
    if (number === 1) {
      lastPage = undefined;
      catalogue.replaceChildren();
    }
    catalogue.setAttribute('aria-busy', 'true');
    searching = true;
    const running = runAnalysis('workspace/clic', { operation: 'catalogue', ...criteria, page: number }, status, searchButton, stopSearch, job => {
      lastPage = job.result.catalogue;
      renderCatalogue(lastPage, number);
    });
    updateControls();
    await running;
    searching = false;
    catalogue.setAttribute('aria-busy', 'false');
    updateControls();
  };
  const saveSearch = async (criteria, syncForm) => {
    const draft = await updateDraft('save-search', criteria);
    if (!draft) {
      const previous = lastSearch || emptySearch;
      licenseFilter.checked = previous.exclude_noncommercial;
      sort.value = previous.sort;
      return;
    }
    if (draft.removed) selectionNotice.textContent = `${draft.removed} non-commercial ${draft.removed === 1 ? 'version' : 'versions'} removed from selection.`;
    syncForm?.(draft.search);
    search(draft.search);
  };
  const emptySearch = { fields: {}, column_filters: {}, sort: 'name_asc', exclude_noncommercial: false };
  const amend = (changes, syncForm) => {
    if (!searchButton.disabled) saveSearch({ ...(lastSearch || emptySearch), ...changes }, syncForm);
  };
  const renderFilters = () => {
    const chips = [];
    for (const [kind, definitions] of [['fields', [...primaryFields, ...otherFields]], ['column_filters', resultFields]]) {
      for (const [key, label] of definitions) {
        const value = lastSearch[kind][key];
        if (!value) continue;
        const description = Array.isArray(value) ? `${value[1] ? 'Exclude' : 'Include'} ${value[0]}` : value;
        const chip = button(`${label} · ${description} ×`, () => {
          const remaining = { ...lastSearch[kind] };
          delete remaining[key];
          amend({ [kind]: remaining }, () => {
            if (kind === 'fields') searchFields.get(key).value = '';
            else {
              const [term, exclude] = columnFilters.get(key);
              term.value = '';
              exclude.value = 'include';
            }
          });
        });
        chip.setAttribute('aria-label', `Remove ${label} filter ${description}`);
        chips.push(chip);
      }
    }
    if (lastSearch.exclude_noncommercial) chips.push(button('Non-commercial licences excluded ×', () => {
      amend({ exclude_noncommercial: false }, () => { licenseFilter.checked = false; });
    }));
    if (chips.length) chips.push(button('Reset filters', () => amend({ fields: {}, column_filters: {}, exclude_noncommercial: false }, applySearchForm)));
    activeFilters.replaceChildren(...chips);
  };
  const renderCatalogue = (data, current = data.page) => {
    const count = data.count;
    const total = data.complete_set ? Math.max(1, Math.ceil(count / data.page_size)) : data.total_pages;
    const previous = button('Previous page', () => search(lastSearch, current - 1));
    const next = button('Next page', () => search(lastSearch, current + 1));
    previous.disabled = current <= 1;
    next.disabled = current >= total;
    const pager = node('div', 'pagination');
    pager.append(node('span', 'muted', `Page ${current} of ${total}`), previous, next);
    const start = (current - 1) * data.page_size;
    const items = data.complete_set ? data.results.slice(start, start + data.page_size) : data.results;
    const grid = table(['Dataset', 'Inventory authors', 'CLIC projects', 'Location', 'Version', 'CLIC ID', 'License', 'Actions'], items.map(item => {
      const add = button('Add version', () => select(item));
      if (eligible(item)) add.dataset.clicSelect = String(item.id);
      add.disabled = saving || !eligible(item) || versions.has(item.id);
      return [button(item.name || item.dataset_slug || 'Dataset', () => inspect(item), 'text-button'),
        item.catalogue_metadata?.['Inventory authors'] || '', item.catalogue_metadata?.Projects || '', item.location,
        item.semantic_version, String(item.id), license(item), add];
    }));
    grid.classList.add('clic-results-scroll');
    grid.tabIndex = 0;
    grid.setAttribute('role', 'region');
    grid.setAttribute('aria-label', 'Scrollable catalogue results');
    grid.querySelector('table').setAttribute('aria-label', 'CLIC catalogue results');
    if (lastSearch.sort.startsWith('name_')) grid.querySelector('thead th').setAttribute('aria-sort', lastSearch.sort === 'name_asc' ? 'ascending' : 'descending');
    const summary = node('p', 'muted clic-result-count', `${count.toLocaleString()} matching ${count === 1 ? 'dataset' : 'datasets'}`);
    summary.setAttribute('role', 'status');
    catalogue.replaceChildren(summary, items.length ? grid : node('p', 'empty', 'No catalogue results match.'), pager);
  };
  const submitSearch = () => {
    if (searchButton.disabled) return;
    const filters = [...columnFilters].filter(([, [term]]) => term.value.trim());
    saveSearch({ fields: Object.fromEntries([...searchFields].map(([key, control]) => [key, control.value.trim()]).filter(([, value]) => value)),
      sort: sort.value, exclude_noncommercial: licenseFilter.checked,
      column_filters: Object.fromEntries(filters.map(([key, [term, exclude]]) => [key, [term.value.trim(), exclude.value === 'exclude']])) });
  };
  licenseFilter.addEventListener('change', () => amend({ exclude_noncommercial: licenseFilter.checked }));
  sort.addEventListener('change', () => amend({ sort: sort.value }));
  const searchActions = node('div', 'clic-actions', searchButton);
  searchActions.append(selectionShortcut, stopSearch, status);
  form.append(filterPanel, searchActions);
  form.addEventListener('submit', event => { event.preventDefault(); submitSearch(); });
  const linkForm = node('form', 'project-form clic-link-form');
  const link = node('input');
  link.type = 'url';
  link.required = true;
  const add = node('button', 'quiet-button', 'Add version by URL');
  add.type = 'submit';
  const stopLink = button('Stop URL lookup', () => {});
  stopLink.disabled = true;
  stopLink.hidden = true;
  const linkStatus = node('p', 'muted');
  linkStatus.setAttribute('aria-live', 'polite');
  linkForm.append(settingsField('CLIC dataset or published-version URL', link), add, stopLink, linkStatus);
  linkForm.addEventListener('submit', event => {
    event.preventDefault();
    if (!draftReady || saving || !inProject()) return;
    const submitted = link.value;
    runAnalysis('workspace/clic', { operation: 'version', url: submitted }, linkStatus, add, stopLink, async job => {
      if (!inProject()) return;
      inspect(job.result.version_record);
      if (await select(job.result.version_record) && link.value === submitted) link.value = '';
    });
  });
  const queryPanel = node('div');
  queryPanel.append(form, activeFilters, catalogue, linkForm);
  const prepare = node('form', 'project-form clic-prepare');
  prepare.id = 'clic-prepare-inventory';
  const tech = projectChoice(prepare, 'Technosphere', 'sqlite', 'Choose a SQLite database');
  const bio = projectChoice(prepare, 'Biosphere', 'sqlite', 'Choose a SQLite database');
  const version = node('input');
  version.value = '3.11';
  const model = node('select');
  model.append(new Option('Cutoff', 'cutoff'), new Option('Consequential', 'consequential'));
  const access = node('input');
  access.type = 'password';
  access.autocomplete = 'off';
  const [savedField, useSaved] = settingCheckbox('Use saved CLIC token', false);
  const tokenStatus = node('span', 'muted');
  tokenStatus.setAttribute('role', 'status');
  const manageToken = async (operation, control) => {
    control.disabled = true;
    tokenStatus.textContent = '';
    try {
      const result = await request('workspace/clic', { ...projectContext(), operation,
        ...(operation === 'remember-token' ? { token: access.value } : {}) });
      access.value = '';
      useSaved.checked = result.saved;
      tokenStatus.textContent = result.saved ? 'Saved in the system credential store.' : 'Saved CLIC token removed.';
    } catch (error) { tokenStatus.textContent = error.message; }
    finally { control.disabled = false; updateControls(); }
  };
  const rememberToken = button('Remember token', () => manageToken('remember-token', rememberToken));
  rememberToken.setAttribute('aria-label', 'Remember CLIC token');
  const forgetToken = button('Forget token', () => {
    if (window.confirm('Remove the saved CLIC token from this computer?')) manageToken('forget-token', forgetToken);
  });
  forgetToken.setAttribute('aria-label', 'Forget saved CLIC token');
  const run = node('button', 'primary-button', 'Prepare export');
  run.type = 'submit';
  const resume = node('button', 'primary-button', 'Resume export');
  resume.type = 'submit';
  const pending = node('select');
  let pendingExports = [];
  const stop = node('button', 'quiet-button', 'Stop');
  stop.type = 'button';
  stop.disabled = true;
  stop.hidden = true;
  const busy = node('p', 'muted');
  busy.setAttribute('aria-live', 'polite');
  const backgroundIssue = node('p', 'clic-background-issue');
  backgroundIssue.setAttribute('role', 'status');
  const backgroundLink = button('Manage databases', openDatabaseManager);
  backgroundLink.hidden = true;
  const backgroundDetails = node('details', 'clic-prepare-group', node('summary', '', 'Background details'));
  const connection = node('details', 'clic-prepare-group', node('summary', '', 'Connection'));
  const resolvedTarget = node('p', 'clic-resolved-target');
  const readiness = node('p', 'muted');
  readiness.setAttribute('role', 'status');
  const setUpConnection = button('Set up connection', () => {
    connection.open = true;
    access.focus();
  });
  let nextAction;
  const goToAction = button('Go to import action', () => {
    nextAction?.focus();
  }, 'text-button');
  const summaryBody = node('div', 'clic-import-summary');
  const summaryFacts = node('dl', 'clic-import-facts');
  const summaryState = node('p', 'clic-import-state');
  const changes = node('p', 'clic-import-changes');
  changes.setAttribute('role', 'status');
  const summaryActions = node('div', 'clic-actions clic-summary-actions');
  const publication = node('div', 'clic-summary-publication');
  const destination = node('dd');
  summaryBody.append(summaryState, summaryFacts, changes, summaryActions, publication);
  const summary = panel('Import summary', summaryBody);
  summary.setAttribute('aria-label', 'Import summary');
  const review = node('details', 'clic-review-details', node('summary', '', 'Review details'));
  const reviewContent = node('div');
  review.append(reviewContent);
  let backgrounds = {};
  let backgroundIssues = {};
  let backgroundValidation;
  let backgroundSequence = 0;
  let backgroundTimer;
  let reviewedJob;
  let activePlan;
  const backgroundInput = () => ({
    technosphere: tech.value, biosphere: bio.value, ecoinvent_version: version.value.trim(), system_model: model.value,
  });
  const targetLabel = target => target?.version ? `ecoinvent ${target.version} ${target.system_model}` : 'Choose a release and model';
  const draftPlan = () => ({
    project: projectContext().project,
    ids: [...versions.keys()],
    technosphere: tech.value,
    biosphere: bio.value,
    target: backgroundValidation?.target,
  });
  const pendingPlan = () => {
    const choice = pendingExports.find(job => job.id === pending.value);
    return choice && { ...choice, project: projectContext().project, ids: choice.versions.map(item => item.id) };
  };
  const updateDestination = () => {
    const value = reviewedJob?.result;
    const openCopy = publication.querySelector('.clic-publication-copy[open] input');
    destination.textContent = openCopy ? (openCopy.value.trim() || 'Enter a new copy name') :
      !value ? 'Choose at review' : value.publishedDatabase || value.existing ||
        (value.issues.length || value.backgroundChanged ? 'Publication blocked' :
          publication.querySelector('input')?.value.trim() || 'Enter a name');
  };
  const updateSummary = () => {
    const draft = draftPlan();
    const value = reviewedJob?.result;
    const receipt = value?.receipt;
    const captured = receipt && {
      project: reviewedJob.project, ids: receipt.root_version_ids,
      technosphere: receipt.technosphere_database, biosphere: receipt.biosphere_database, target: receipt.target,
    };
    const resumable = pendingPlan();
    const showReview = !activePlan && !resumable && captured;
    const plan = activePlan || resumable || captured || draft;
    const selectionChanged = showReview && [...plan.ids].sort().join(',') !== [...draft.ids].sort().join(',');
    const draftTargetChanged = draft.target ?
      plan.target?.version !== draft.target.version || plan.target?.system_model !== draft.target.system_model :
      backgroundValidation?.field === 'target';
    const draftBackgroundChanged = showReview && (plan.technosphere !== draft.technosphere ||
      plan.biosphere !== draft.biosphere || draftTargetChanged);
    const changed = selectionChanged || draftBackgroundChanged;
    const stale = showReview && value.backgroundChanged;
    const needsReview = changed || stale;
    changes.textContent = [
      stale && 'A source database changed. Prepare and review the inventory again.',
      changed && `Draft changed: ${[selectionChanged && 'Selected versions', draftBackgroundChanged && 'Background']
        .filter(Boolean).join(' and ')}. This review keeps the inputs shown above.`,
    ].filter(Boolean).join(' ');
    summaryState.textContent = activePlan ? 'Preparing inventory' : resumable ? 'Pending export' : showReview ?
      (value.publishedDatabase ? 'Published inventory' : value.existing ? 'Existing matching import' :
        stale ? 'Review out of date' : value.issues.length ? 'Review blocked' : 'Ready to review') : 'Current draft';
    const linking = showReview ? `${value.issues.length} unresolved ${value.issues.length === 1 ? 'link' : 'links'}` : 'Pending verification';
    const facts = [
      ['Brightway Project', plan.project],
      ['Selected CLIC versions', plan.ids.length ? `${plan.ids.length} (${plan.ids.map(id => `#${id}`).join(', ')})` : '0'],
      ['Technosphere', plan.technosphere || 'Choose a database'],
      ['Biosphere', plan.biosphere || 'Choose a database'],
      ['Resolved export target', targetLabel(plan.target)],
      ['Destination database', destination],
      ['Unresolved links', linking],
    ];
    if (showReview) updateDestination();
    else destination.textContent = 'Choose at review';
    summaryFacts.replaceChildren(...facts.map(([label, detail]) => {
      const fact = node('div', '', node('dt', '', label));
      fact.append(typeof detail === 'string' ? node('dd', '', detail) : detail);
      return fact;
    }));
    const action = publication.querySelector('[data-clic-review-action]');
    if (action) {
      action.classList.toggle('primary-button', !needsReview);
      action.classList.toggle('quiet-button', Boolean(needsReview));
      if (!value.existing) action.textContent = changed ? 'Publish this review' : 'Publish reviewed inventory';
    }
    run.textContent = needsReview ? 'Prepare new review' : 'Prepare export';
    run.hidden = Boolean(activePlan || resumable || (showReview && !needsReview && !value.issues.length));
    resume.hidden = !resumable || Boolean(activePlan);
    for (const control of [run, resume]) {
      if (control.hidden) control.removeAttribute('form');
      else control.setAttribute('form', prepare.id);
    }
    publication.hidden = !showReview;
    review.hidden = !showReview;
  };
  const updateControls = () => {
    const changing = !draftReady || saving;
    const issue = Object.hasOwn(backgroundIssues, tech.value) ? backgroundIssues[tech.value] : '';
    searchButton.disabled = licenseFilter.disabled = sort.disabled = changing || searching;
    if (!checking) recheck.disabled = changing || !versions.size;
    const selectionBlocked = [...versions.values()].some(saved => {
      const item = checked(saved);
      return !availability.has(saved.id) || !eligible(item) || item.check_error;
    });
    const tokenSelected = Boolean(access.value.trim() || useSaved.checked);
    const validatingBackground = !issue && Boolean(tech.value && bio.value && !backgroundValidation);
    backgroundIssue.textContent = issue || backgroundValidation?.error || '';
    backgroundLink.hidden = !issue;
    if (issue || backgroundValidation?.field === 'target') backgroundDetails.open = true;
    const blocked = !backgroundValidation?.target;
    resolvedTarget.textContent = validatingBackground ? 'Checking export target…' :
      tech.value ? targetLabel(backgroundValidation?.target) : 'Export target pending background selection';
    readiness.textContent = changing ? 'Loading Project selection…' : checking ? 'Checking selected versions…' :
      !versions.size ? 'Select a CLIC version.' : selectionBlocked ? 'Check the selected versions.' :
        validatingBackground ? 'Checking background compatibility…' :
          blocked ? 'Choose a compatible background pair.' : !tokenSelected ? 'A CLIC export token is required.' :
          useSaved.checked && !access.value.trim() ? 'Ready to prepare · Saved token selected' : 'Ready to prepare';
    run.disabled = Boolean(changing || checking || activePlan || blocked || !versions.size || selectionBlocked || !tokenSelected);
    resume.disabled = !pendingPlan() || Boolean(activePlan) || !tokenSelected;
    const previewAdd = preview.querySelector('[data-clic-preview-add]');
    if (previewAdd) previewAdd.disabled = changing || !eligible(previewed) || versions.has(previewed.id);
    comparison.updateActions(preview, changing);
    comparison.updateActions(versionsView, changing);
    for (const action of catalogue.querySelectorAll('[data-clic-select]')) {
      action.disabled = changing || versions.has(Number(action.dataset.clicSelect));
    }
    updateSummary();
    setUpConnection.hidden = tokenSelected || (run.hidden && resume.hidden) ||
      (!pendingPlan() && (blocked || !versions.size || selectionBlocked));
    nextAction = [run, resume, setUpConnection, ...(publication.hidden ? [] : publication.querySelectorAll('button'))]
      .find(control => !control.disabled && !control.hidden && !control.closest('details:not([open])'));
    goToAction.hidden = !nextAction;
    if (nextAction) goToAction.textContent = `Go to ${nextAction.textContent}`;
  };
  const checkBackground = (delay = 0) => {
    clearTimeout(backgroundTimer);
    const sequence = ++backgroundSequence;
    backgroundValidation = undefined;
    updateControls();
    const input = backgroundInput();
    if (!input.technosphere || !input.biosphere || Object.hasOwn(backgroundIssues, input.technosphere)) return;
    const context = projectContext();
    backgroundTimer = setTimeout(async () => {
      let result;
      try {
        result = await request('workspace/clic', { ...context, operation: 'validate-background', ...input });
      } catch (error) {
        result = { error: error.message };
      }
      if (sequence !== backgroundSequence || !inProject() || projectContext().revision !== context.revision) return;
      backgroundValidation = result;
      updateControls();
    }, delay);
  };
  tech.addEventListener('change', () => {
    const selected = Object.hasOwn(backgrounds, tech.value) ? backgrounds[tech.value] : null;
    if (selected) {
      version.value = selected.profile.version;
      model.value = selected.profile.system_model;
      if (selected.biospheres.length === 1) bio.value = selected.biospheres[0];
    }
    checkBackground();
  });
  bio.addEventListener('change', () => checkBackground());
  version.addEventListener('input', () => checkBackground(150));
  model.addEventListener('change', () => checkBackground());
  access.addEventListener('input', updateControls);
  useSaved.addEventListener('change', updateControls);
  pending.addEventListener('change', updateControls);
  const refresh = async () => {
    if (!inProject()) return;
    const sequence = ++refreshSequence;
    const draftAtStart = draftSequence;
    const context = projectContext();
    try {
      const data = await request(`workspace/clic?${new URLSearchParams(context)}`);
      if (!inProject() || projectContext().revision !== context.revision || refreshSequence !== sequence) return;
      backgrounds = data.backgrounds;
      backgroundIssues = data.background_issues;
      importedVersions = data.imported;
      pendingExports = data.pending;
      const selected = pending.value;
      const options = pendingExports.map(job => new Option(`${job.versions.map(describe).join(', ')} · ${job.technosphere}`, job.id));
      pending.replaceChildren(new Option('Choose a pending export', ''), ...options);
      if (options.some(option => option.value === selected)) pending.value = selected;
      resumeFields.hidden = !pendingExports.length;
      if (!saving && draftAtStart === draftSequence) {
        const initial = !draftReady;
        draftReady = true;
        setSelection(data.draft.versions);
        comparison.sync(data.draft.comparison);
        redraw();
        updateControls();
        if (data.draft.search && (initial || JSON.stringify(lastSearch) !== JSON.stringify(data.draft.search))) {
          applySearchForm(data.draft.search);
          ++previewSequence;
          previewed = undefined;
          preview.replaceChildren();
          search(data.draft.search);
        } else if (previewed) {
          renderPreview(previewed);
        }
        if ([...versions.keys()].some(id => !availability.has(id))) recheck.click();
      } else {
        redraw();
        if (previewed) renderPreview(previewed);
        updateControls();
      }
      checkBackground();
    } catch (error) { busy.textContent = error.message; }
  };
  workspace.addEventListener('workspace-resume', async () => {
    await refresh();
    if (!reviewedJob || currentProjectIdentity() !== projectIdentity) return;
    try {
      const job = await request(`job?id=${encodeURIComponent(reviewedJob.id)}`);
      if (inProject() && reviewedJob.id === job.id &&
        (job.result.existing !== reviewedJob.result.existing ||
          job.result.publishedDatabase !== reviewedJob.result.publishedDatabase ||
          job.result.backgroundChanged !== reviewedJob.result.backgroundChanged)) showReview(job);
    } catch (error) { busy.textContent = error.message; }
  });
  const showReview = (job, reveal = false) => {
    reviewedJob = job;
    publication.replaceChildren();
    reviewContent.replaceChildren(inventoryReview(job, next => {
      if (reviewedJob?.id === job.id) showReview(next);
    }, { actions: publication, updateDestination, details: review }));
    if (reveal) review.open = false;
    updateControls();
    if (reveal && workspace.isConnected) summary.scrollIntoView({ block: 'nearest' });
  };
  workspace.addEventListener('clic-open-review', event => {
    pending.value = '';
    showReview(event.detail, true);
  });
  const submit = async operation => {
    if (activePlan) return;
    if (operation === 'export' && run.disabled) return;
    if (operation === 'resume' && pending.value === '') return showMessage('Choose a pending export.', true);
    const [start, other] = operation === 'resume' ? [resume, run] : [run, resume];
    activePlan = operation === 'resume' ? pendingPlan() : draftPlan();
    other.disabled = true;
    updateSummary();
    try {
      await runAnalysis('workspace/clic', { operation, pending: pending.value, versions: [...versions.keys()], use_selection: true,
        ...backgroundInput(),
        token: access.value, use_saved_token: useSaved.checked },
      busy, start, stop, job => {
        access.value = '';
        pending.value = '';
        showReview(job, true);
      });
    } finally {
      activePlan = undefined;
      if (/token|credential|unauthorized|authentication/i.test(busy.textContent)) connection.open = true;
      if (/ecoinvent|biosphere|technosphere|system model/i.test(busy.textContent)) backgroundDetails.open = true;
      updateControls();
    }
    await refresh();
  };
  const targetFields = node('div', 'clic-prepare-target', settingsField('ecoinvent version', version));
  targetFields.append(settingsField('System model', model));
  const tokenActions = node('div', 'clic-actions clic-token-actions', rememberToken);
  tokenActions.append(forgetToken, externalLink('Get a CLIC token', 'https://clic.psi.ch/accounts/profile/', 'text-button'));
  summaryActions.append(run, resume, setUpConnection, stop, busy);
  const resumeFields = node('div', 'clic-pending', settingsField('Pending export', pending));
  resumeFields.hidden = true;
  backgroundDetails.append(targetFields);
  connection.append(settingsField('CLIC export token', access), savedField, tokenActions, tokenStatus);
  prepare.append(resolvedTarget, readiness, backgroundIssue, backgroundLink, goToAction, backgroundDetails, connection, resumeFields);
  prepare.addEventListener('submit', event => {
    event.preventDefault();
    const control = pending.value ? resume : run;
    if (!control.hidden && !control.disabled) submit(control === resume ? 'resume' : 'export');
  });
  const preparePanel = panel('Prepare inventory', prepare);
  const side = node('div', 'results-stack clic-workflow', preparePanel);
  const selectedPanel = panel('Selected versions', versionsView);
  selectedPanel.append(comparison.toolbar);
  side.append(selectedPanel);
  const cataloguePanel = panel('Catalogue', queryPanel);
  cataloguePanel.classList.add('clic-catalogue-panel');
  const layout = node('div', 'clic-catalogue-layout', cataloguePanel);
  layout.append(side, preview);
  workspace.append(summary, review, layout, comparison.dialog);
  redraw();
  if (initialReview) showReview(initialReview, true);
  else updateControls();
  refresh();
}
