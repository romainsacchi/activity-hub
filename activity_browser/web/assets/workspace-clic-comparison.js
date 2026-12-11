const fields = [
  ['Reference product', 'Reference product'], ['Unit', 'Unit'], ['Location', 'Location'],
  ['License', 'License'], ['Source publication', 'Source publication'],
  ['Publication authors', 'Publication authors'], ['Inventory authors', 'Inventory authors'],
  ['Inventory reference year', 'Inventory reference year'], ['Recorded source background', 'Source background'],
];

export function clicComparison({ node, button, table, runAnalysis, updateDraft, inProject }) {
  let picks = [];
  const records = new Map();
  const toolbar = node('div', 'clic-comparison-tools');
  toolbar.tabIndex = -1;
  toolbar.setAttribute('role', 'group');
  toolbar.setAttribute('aria-label', 'CLIC comparison');
  const list = node('ul', 'clic-comparison-picks');
  list.setAttribute('aria-label', 'CLIC comparison picks');
  const open = button('Compare versions (0)', () => {
    dialog.showModal();
    lookup();
  });
  open.disabled = true;
  const notice = node('p', 'muted');
  notice.setAttribute('role', 'status');
  toolbar.append(open, notice, list);

  const dialog = node('dialog', 'clic-comparison-dialog');
  dialog.setAttribute('aria-label', 'CLIC comparison');
  const close = button('×', () => dialog.close(), 'quiet-button clic-preview-close');
  close.setAttribute('aria-label', 'Close comparison');
  close.autofocus = true;
  const heading = node('div', 'clic-comparison-heading', node('h2', '', 'CLIC comparison'));
  heading.append(close);
  const status = node('p', 'muted');
  status.setAttribute('role', 'status');
  const details = node('div', 'clic-comparison-grid');
  const scroller = node('div', 'table-scroll');
  scroller.tabIndex = 0;
  scroller.setAttribute('role', 'region');
  scroller.setAttribute('aria-label', 'Scrollable version comparison');
  details.append(scroller);
  const retry = button('Retry metadata', () => lookup(true));
  const stop = button('Stop comparison lookup', () => {});
  stop.hidden = true;
  const actions = node('div', 'clic-actions', retry);
  actions.append(stop, status);
  dialog.append(heading, actions, details);
  const identity = (saved, record) => [
    record?.name || saved.name || record?.dataset_slug || saved.dataset_slug || 'Dataset',
    record?.semantic_version || saved.semantic_version || 'Version not reported',
    `CLIC ID ${saved.id}`,
  ].join(' · ');

  const render = () => {
    const columns = picks.map(saved => {
      const record = records.get(saved.id);
      const label = node('div', 'clic-comparison-identity', node('strong', '', identity(saved, record)));
      const message = record?.check_error ? `Lookup failed. ${record.check_error}` :
        record?.unavailable || (!record ? 'Metadata pending' : '');
      if (message) label.append(node('span', 'muted', message));
      return label;
    });
    const grid = table(['Field', ...columns], fields.map(([label, key]) => {
      const values = picks.map(({ id }) => {
        const record = records.get(id);
        if (!record || record.check_error) return 'Metadata unavailable';
        if (!record.catalogue_metadata) return 'Version unavailable';
        const metadata = record.catalogue_metadata;
        return (key === 'License' && (record.selected_license_label || record.selected_license)) ||
          metadata[key] || (key === 'Source publication' && (metadata['Source citation'] || metadata['Source DOI'])) || 'Not reported';
      });
      const recognized = values.filter((_, index) => {
        const record = records.get(picks[index].id);
        return record?.catalogue_metadata && !record.check_error;
      });
      const field = node('div', '', label);
      if (new Set(recognized).size > 1) field.append(node('span', 'clic-comparison-difference', 'Different'));
      return [field, ...values];
    }));
    const gridTable = grid.querySelector('table');
    gridTable.setAttribute('aria-label', 'Version comparison');
    for (const cell of gridTable.querySelectorAll('tbody tr > td:first-child')) {
      const label = node('th');
      label.scope = 'row';
      label.append(...cell.childNodes);
      cell.replaceWith(label);
    }
    const left = scroller.scrollLeft;
    const top = scroller.scrollTop;
    scroller.replaceChildren(gridTable);
    scroller.scrollLeft = left;
    scroller.scrollTop = top;
  };

  const lookup = async (all = false) => {
    const ids = picks.map(({ id }) => id).filter(id => all || !records.has(id));
    if (!ids.length || retry.disabled) return;
    await runAnalysis('workspace/clic', { operation: 'check-versions', ids }, status, retry, stop, job => {
      if (!inProject()) return;
      for (const item of job.result.versions) {
        if (picks.some(pick => pick.id === item.id)) records.set(item.id, item);
      }
      render();
    });
  };
  const sync = entries => {
    if (JSON.stringify(picks) === JSON.stringify(entries)) return;
    picks = entries;
    for (const id of records.keys()) if (!picks.some(pick => pick.id === id)) records.delete(id);
    open.textContent = `Compare versions (${picks.length})`;
    open.disabled = picks.length < 2;
    notice.textContent = picks.length === 3 ? 'Comparison full. Remove a version to add another.' : '';
    list.replaceChildren(...picks.map(item => {
      const remove = button('Remove', async () => {
        const index = picks.findIndex(pick => pick.id === item.id);
        if (await updateDraft('remove-comparison-version', { id: item.id })) {
          (list.children[index] || list.lastElementChild)?.querySelector('button')?.focus();
        }
      });
      remove.setAttribute('aria-label', `Remove ${identity(item)} from comparison`);
      const row = node('li', '', node('span', '', identity(item)));
      row.append(remove);
      return row;
    }));
    if (dialog.open && picks.length < 2) dialog.close();
    if (dialog.open) render();
  };
  const updateActions = (container, changing) => {
    for (const action of container.querySelectorAll('[data-clic-compare]')) {
      const added = picks.some(item => item.id === Number(action.dataset.clicCompare));
      action.textContent = added ? 'In comparison' : 'Add to comparison';
      action.disabled = changing || added || picks.length >= 3;
    }
  };
  const add = item => {
    const action = button('Add to comparison', async () => {
      if (document.activeElement === action) toolbar.focus({ preventScroll: true });
      const draft = await updateDraft('compare-version', { version: item });
      if (document.activeElement !== toolbar) return;
      if (draft) list.children[picks.findIndex(pick => pick.id === item.id)]?.querySelector('button')?.focus();
      else if (action.isConnected && !action.disabled) action.focus();
    });
    action.dataset.clicCompare = item.id;
    return action;
  };
  open.addEventListener('click', render);
  return { toolbar, dialog, add, sync, updateActions };
}
