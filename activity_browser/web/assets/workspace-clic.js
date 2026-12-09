export function openClic({
  liveWorkspace, currentProjectIdentity, node, workspaceChoices, settingsField, settingCheckbox,
  workspaceField, projectChoice, button, openDatabase, table, panel, runAnalysis, request, projectContext,
  externalLink, inventoryReview, showMessage, workspaceColumns,
}) {
  const { page: workspace, restored } = liveWorkspace('CLIC', 'Inventory catalogue', 'clic');
  if (restored) return;
  const projectIdentity = currentProjectIdentity();
  const form = node('form', 'project-form');
  const search = node('input');
  search.type = 'search';
  const field = workspaceChoices(form, 'Search by', [
    ['name', 'Dataset name'], ['reference_product', 'Reference product'], ['location', 'Location'],
    ['unit', 'Unit'], ['author', 'Author'], ['project', 'Project name'], ['keyword', 'Keyword'],
    ['classification_node', 'Classification code'], ['publication_year', 'Source publication year'],
    ['inventory_reference_year', 'Inventory reference year'],
  ]);
  form.append(settingsField('Search datasets', search));
  const [licenseField, licenseFilter] = settingCheckbox('Exclude non-commercial licenses', false);
  form.append(licenseField);
  const filterPanel = node('details', 'clic-column-filters', node('summary', '', 'Filter result columns'));
  const columnFilters = new Map();
  for (const [key, label] of [['name', 'Inventory name'], ['location', 'Location'], ['semantic_version', 'Version'], ['id', 'CLIC ID']]) {
    const controls = node('div', 'project-form');
    const term = workspaceField(controls, `Filter by ${label}`);
    const exclude = workspaceChoices(controls, `${label} filter action`, [['include', 'Include'], ['exclude', 'Exclude']]);
    filterPanel.append(controls);
    columnFilters.set(key, [term, exclude]);
  }
  const searchButton = node('button', 'primary-button', 'Search catalogue');
  searchButton.type = 'submit';
  const stopSearch = node('button', 'quiet-button', 'Stop');
  stopSearch.type = 'button';
  stopSearch.disabled = true;
  const status = node('p', 'muted');
  status.setAttribute('aria-live', 'polite');
  const catalogue = node('div');
  const versions = new Map();
  const versionsView = node('div');
  const preview = node('div');
  let importedVersions = {};
  const describe = item => [item.name || item.dataset_slug || 'Dataset', item.semantic_version, `#${item.id}`].filter(Boolean).join(' · ');
  const license = item => item.selected_license_label || item.selected_license || 'License undisclosed';
  const eligible = item => item.downloads_available && !(licenseFilter.checked && item.noncommercial);
  let previewed;
  const select = item => {
    if (!eligible(item)) return;
    versions.set(item.id, item);
    redraw();
  };
  const inspect = item => {
    previewed = item;
    const facts = node('dl', 'output-metadata sample-facts');
    for (const [name, value] of Object.entries({ License: license(item), ...item.catalogue_metadata })) {
      facts.append(node('dt', '', name), node('dd', '', value));
    }
    const addVersion = button('Add previewed version', () => select(item));
    addVersion.disabled = !eligible(item) || versions.has(item.id);
    const content = [facts, addVersion, button('Close preview', () => { previewed = undefined; preview.replaceChildren(); })];
    if (item.description) content.unshift(node('p', 'activity-description', item.description));
    for (const database of importedVersions[item.id] || []) {
      content.push(button(`Open imported inventory ${database}`, () => openDatabase(database)));
    }
    if (!eligible(item)) content.push(node('p', 'empty', !item.downloads_available ?
      'This version is unavailable to download.' : 'This version is excluded by the license filter.'));
    preview.replaceChildren(panel(describe(item), content));
  };
  const redraw = () => {
    const rows = [...versions.values()].map(item => [button(describe(item), () => inspect(item), 'text-button'), license(item),
      button('Remove', () => { versions.delete(item.id); redraw(); })]);
    versionsView.replaceChildren(rows.length ? table(['Selected version', 'License', 'Actions'], rows) : node('p', 'empty', 'Select one or more exact published versions.'));
    if (previewed) inspect(previewed);
  };
  let lastSearch;
  let lastPage;
  let sorting = { column: 'name', direction: 'asc' };
  const columns = [['name', 'Inventory'], ['location', 'Location'], ['semantic_version', 'Version'], ['id', 'CLIC ID']];
  const renderCatalogue = data => {
    const previous = button('Previous page', () => page(data.page - 1, -1));
    const next = button('Next page', () => page(data.page + 1, 1));
    previous.disabled = data.page <= 1 || data.previous === null;
    next.disabled = !data.next;
    const pager = node('div', 'pagination');
    pager.append(previous, next);
    const items = data.results.filter(item => !licenseFilter.checked || !item.noncommercial);
    const multiplier = sorting.direction === 'asc' ? 1 : -1;
    items.sort((left, right) => multiplier * String(left[sorting.column] ?? '').localeCompare(
      String(right[sorting.column] ?? ''), undefined, { numeric: sorting.column === 'id' || sorting.column === 'semantic_version' }));
    const grid = table([...columns.map(([, label]) => label), 'License', 'Actions'], items.map(item => {
      const add = button('Add version', () => select(item));
      add.disabled = !eligible(item);
      return [button(item.name || item.dataset_slug || 'Dataset', () => inspect(item), 'text-button'), item.location,
        item.semantic_version, String(item.id), license(item), add];
    }));
    for (const [index, [column, label]] of columns.entries()) {
      const cell = grid.querySelectorAll('thead th')[index];
      const active = sorting.column === column;
      if (active) cell.setAttribute('aria-sort', sorting.direction === 'asc' ? 'ascending' : 'descending');
      cell.replaceChildren(button(label, () => {
        sorting = { column, direction: active && sorting.direction === 'asc' ? 'desc' : 'asc' };
        renderCatalogue(data);
        catalogue.querySelectorAll('thead button')[index]?.focus();
      }, 'text-button'));
    }
    catalogue.replaceChildren(items.length ? grid : node('p', 'empty', 'No catalogue results match.'), pager);
  };
  const page = async (number, direction = 1) => {
    await runAnalysis('workspace/clic', { operation: 'catalogue', ...lastSearch, page: number, direction }, status, searchButton, stopSearch, job => {
      const data = job.result.catalogue;
      lastPage = { ...data, page: data.page || number };
      renderCatalogue(lastPage);
    });
    if (lastSearch.exclude_noncommercial !== licenseFilter.checked && workspace.isConnected) submitSearch();
  };
  const submitSearch = () => {
    if (searchButton.disabled) return;
    const filters = [...columnFilters].filter(([, [term]]) => term.value.trim());
    lastSearch = { query: search.value, field: field.value, exclude_noncommercial: licenseFilter.checked,
      column_filters: Object.fromEntries(filters.map(([key, [term, exclude]]) => [key, [term.value.trim(), exclude.value === 'exclude']])) };
    page(1);
  };
  licenseFilter.addEventListener('change', () => {
    if (licenseFilter.checked) for (const [id, item] of versions) if (item.noncommercial) versions.delete(id);
    redraw();
    if (lastPage) renderCatalogue(lastPage);
    if (lastSearch) submitSearch();
  });
  form.append(filterPanel, searchButton, stopSearch, status);
  form.addEventListener('submit', event => { event.preventDefault(); submitSearch(); });
  const linkForm = node('form', 'project-form');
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
    runAnalysis('workspace/clic', { operation: 'version', url: link.value }, linkStatus, add, stopLink, job => {
      select(job.result.version_record);
      inspect(job.result.version_record);
      link.value = '';
    });
  });
  const queryPanel = node('div');
  queryPanel.append(form, catalogue, linkForm, preview, versionsView);
  redraw();
  const prepare = node('form', 'project-form');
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
    finally { control.disabled = false; }
  };
  const rememberToken = button('Remember CLIC token', () => manageToken('remember-token', rememberToken));
  const forgetToken = button('Forget saved CLIC token', () => {
    if (window.confirm('Remove the saved CLIC token from this computer?')) manageToken('forget-token', forgetToken);
  });
  const run = node('button', 'primary-button', 'Prepare export');
  run.type = 'submit';
  const resume = button('Resume export', () => submit('resume'));
  const pending = node('select');
  const stop = node('button', 'quiet-button', 'Stop');
  stop.type = 'button';
  stop.disabled = true;
  const busy = node('p', 'muted');
  busy.setAttribute('aria-live', 'polite');
  const review = node('div');
  let backgrounds = {};
  let reviewedJob;
  let existingImport;
  let exportRunning = false;
  tech.addEventListener('change', () => {
    const selected = backgrounds[tech.value];
    if (!selected) return;
    version.value = selected.profile.version;
    model.value = selected.profile.model;
    bio.value = selected.biosphere;
  });
  const refresh = async () => {
    if (currentProjectIdentity() !== projectIdentity) return;
    try {
      const data = await request('workspace/clic');
      if (currentProjectIdentity() !== projectIdentity) return;
      backgrounds = data.backgrounds;
      importedVersions = data.imported;
      if (previewed) inspect(previewed);
      const jobs = data.pending;
      const selected = pending.value;
      const options = jobs.map(job => new Option(`${job.versions.map(describe).join(', ')} · ${job.technosphere}`, job.id));
      pending.replaceChildren(new Option('Choose a pending export', ''), ...options);
      if (options.some(option => option.value === selected)) pending.value = selected;
      resume.disabled = exportRunning || !jobs.length;
    } catch (error) { busy.textContent = error.message; }
  };
  workspace.addEventListener('workspace-resume', async () => {
    await refresh();
    if (!reviewedJob || currentProjectIdentity() !== projectIdentity) return;
    try {
      const job = await request(`job?id=${encodeURIComponent(reviewedJob)}`);
      if (currentProjectIdentity() === projectIdentity && reviewedJob === job.id && job.result.existing !== existingImport) showReview(job);
    } catch (error) { busy.textContent = error.message; }
  });
  const showReview = job => {
    reviewedJob = job.id;
    existingImport = job.result.existing;
    review.replaceChildren(inventoryReview(job));
  };
  const submit = async operation => {
    if (exportRunning) return;
    if (operation === 'resume' && pending.value === '') return showMessage('Choose a pending export.', true);
    const [start, other] = operation === 'resume' ? [resume, run] : [run, resume];
    exportRunning = true;
    other.disabled = true;
    try {
      await runAnalysis('workspace/clic', { operation, pending: pending.value, versions: [...versions.values()],
        technosphere: tech.value, biosphere: bio.value, ecoinvent_version: version.value, system_model: model.value,
        token: access.value, use_saved_token: useSaved.checked },
      busy, start, stop, job => {
        access.value = '';
        showReview(job);
      });
    } finally {
      exportRunning = false;
      run.disabled = false;
    }
    await refresh();
  };
  prepare.append(settingsField('ecoinvent version', version),
    settingsField('System model', model), settingsField('CLIC export token', access),
    externalLink('Get a CLIC token', 'https://clic.psi.ch/accounts/profile/', 'text-button'),
    savedField, rememberToken, forgetToken, tokenStatus,
    run, settingsField('Pending export', pending), resume, stop);
  prepare.addEventListener('submit', event => { event.preventDefault(); submit('export'); });
  workspace.append(panel('Catalogue and selected versions', queryPanel),
    workspaceColumns([panel('Prepare inventory', prepare)], [busy, review]));
  refresh();
}
