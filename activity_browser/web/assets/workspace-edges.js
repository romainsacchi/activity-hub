const modes = [['consumer', 'Consumer'], ['supplier', 'Supplier'], ['weighted', 'Method-weighted countries']];
const pageSize = 40;
const exchangeOrders = [['reported', 'Reported order'], ['magnitude', 'Impact magnitude'],
  ['impact', 'Highest impact'], ['factor', 'Highest factor'], ['amount', 'Highest amount']];
let boundaries;

function locationKey(location) {
  // Keep existing country links while separating structured keys from literal codes.
  if (Array.isArray(location) || (typeof location === 'string' && location.startsWith('location:'))) {
    return `location:${JSON.stringify(location)}`;
  }
  return String(location ?? '');
}

function locationLabel(location) {
  return Array.isArray(location) ? location.join(': ') : location || '';
}

function locationCode(location) {
  return Array.isArray(location) ? JSON.stringify(location) : location;
}

function nextRegionControl(event, controls) {
  const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[event.key];
  if (step == null && event.key !== 'Home' && event.key !== 'End') return;
  event.preventDefault();
  const position = controls.indexOf(event.target);
  if (event.key === 'Home') return controls[0];
  if (event.key === 'End') return controls.at(-1);
  return controls[(position + step + controls.length) % controls.length];
}

function exchangeCounts(matched, unmatched, components) {
  const count = (value, label) => `${value.toLocaleString()} ${label}${value === 1 ? '' : 's'}`;
  const parts = [count(matched, 'matched exchange'), count(unmatched, 'unmatched exchange')];
  if (components) parts.push(count(components, 'weighted country component'));
  return parts.join(' · ');
}

function numericExchangeValues(row, split) {
  const [, , amount, factor, impact] = row;
  return split ? [amount * split[2], split[3] / split[2], amount * split[3]] : [amount, factor, impact];
}

function sortedExchanges(rows, weighted, order) {
  if (order === 'reported') return rows;
  const metric = { amount: 0, factor: 1, impact: 2, magnitude: 2 }[order];
  return rows.map(entry => {
    const values = weighted ? numericExchangeValues(...entry) : numericExchangeValues(entry);
    const value = values[metric];
    return { entry, value: order === 'magnitude' && value != null ? Math.abs(value) : value };
  }).sort((a, b) => d3.descending(a.value ?? -Infinity, b.value ?? -Infinity)).map(item => item.entry);
}

function auditFor(record) {
  if (record.geographicAudit) return record.geographicAudit;
  const nodes = [];
  const inventory = (record.audit || []).map(([supplier, consumer, location, amount, factor, impact]) => {
    const index = nodes.length;
    // Resolve only a literal boundary key. ME is shared by Montenegro and IMAGE.
    const geometry = typeof location === 'string' && location !== 'ME' ? location : null;
    nodes.push({ name: supplier }, { name: consumer, location, geometry });
    return [index, index + 1, amount, factor, impact, null];
  });
  return { nodes, inventory, splits: [] };
}

export function edgesExplorer(ui, assessment, { initial = {}, onChange = () => {} } = {}) {
  const { node, button, settingsField, actionGroup, optionDisclosure, table, download, formatFlowAmount } = ui;
  if (!assessment.results.length) return node('p', 'empty', 'This assessment contains no result rows.');
  const audits = assessment.results.map(auditFor);
  const canUse = (index, mode) => mode === 'consumer' ||
    (mode === 'weighted' ? Boolean(audits[index]?.splits.length)
      : Boolean(assessment.results[index]?.geographicAudit));
  const defaultMode = index => canUse(index, assessment.defaultGeography || 'consumer')
    ? assessment.defaultGeography || 'consumer' : 'consumer';
  const details = new Map();
  let index = assessment.results[Number(initial.case)] && initial.case != null ? Number(initial.case) : 0;
  let mode = modes.some(([key]) => key === initial.geography) && canUse(index, initial.geography)
    ? initial.geography : defaultMode(index);
  const selectionScope = () => JSON.stringify([index, mode]);
  if (initial.region != null) details.set(selectionScope(), initial.region);
  const lastMode = new Map([[index, mode]]);
  const resultCase = node('select');
  resultCase.append(...assessment.results.map((record, i) => new Option(record.label, i)));
  resultCase.value = String(index);
  const geography = node('select');
  geography.append(...modes.map(([id, label]) => new Option(label, id)));
  const order = node('select');
  order.append(new Option('Impact magnitude', 'magnitude'), new Option('Highest impact', 'impact'), new Option('Geography name', 'name'));
  const matching = node('select');
  matching.append(new Option('All exchanges', 'all'), new Option('Matched', 'matched'), new Option('Unmatched', 'unmatched'));
  const search = node('input');
  search.type = 'search';
  search.placeholder = 'Geography, supplier, or consumer';
  const filters = node('div', 'project-form', settingsField('Search results', search));
  filters.append(settingsField('Match status', matching), settingsField('Sort geographies', order));
  const controls = node('div', 'edges-result-controls', settingsField('Assessed reference flow', resultCase));
  controls.append(settingsField('Geography', geography), optionDisclosure('Filters and sorting', filters));
  const heading = node('div', 'edges-score');
  const references = node('p', 'muted edges-references');
  const coverage = node('p', 'muted edges-coverage');
  coverage.setAttribute('aria-live', 'polite');
  const legend = node('div', 'edges-legend');
  const geographyNotes = node('p', 'muted');
  const ranked = node('div', 'edges-ranked');
  ranked.setAttribute('role', 'region');
  ranked.setAttribute('aria-label', 'Ranked geographies');
  ranked.setAttribute('aria-description', 'Use arrow keys to move between geographies and Enter to select one.');
  ranked.tabIndex = -1;
  const inspector = node('section', 'edges-inspector');
  inspector.setAttribute('aria-label', 'Region inspector');
  const inspectorInfo = node('p', 'muted');
  const map = node('div', 'edges-map');
  const mapStatus = node('p', 'muted', 'Loading map…');
  mapStatus.setAttribute('role', 'status');
  const svg = d3.select(map).append('svg').attr('viewBox', '0 0 850 430')
    .attr('role', 'group').attr('aria-label', 'Geographic impact map')
    .attr('aria-description', 'Use arrow keys to move between mapped regions and Enter to select one.');
  const plot = svg.append('g');
  const zoom = d3.zoom().scaleExtent([1, 18]).filter(event => !event.button && (event.type !== 'wheel' || event.ctrlKey))
    .on('zoom', event => plot.attr('transform', event.transform));
  svg.call(zoom).on('dblclick.zoom', null);
  const camera = node('div', 'edges-map-tools',
    button('Zoom in', () => svg.call(zoom.scaleBy, 1.5)));
  camera.append(button('Zoom out', () => svg.call(zoom.scaleBy, 1 / 1.5)),
    button('Reset map', () => svg.call(zoom.transform, d3.zoomIdentity)));
  map.append(camera, mapStatus);
  const rankedUnit = node('span', 'muted edges-ranked-unit');
  const rankedPanel = node('section', 'edges-ranked-panel', node('h3', '', 'Geographies'));
  const inspectSelection = button('Inspect exchanges', () => {
    inspector.firstElementChild?.focus();
  }, 'text-button');
  inspectSelection.tabIndex = 0;
  rankedPanel.append(rankedUnit, ranked, inspectSelection);
  const layout = node('div', 'edges-map-layout', map);
  layout.append(rankedPanel);
  const stages = node('div');
  const audit = node('div');
  const auditOptions = optionDisclosure('Full exchange audit', audit);
  const stageOptions = optionDisclosure('Matching details', stages);
  const report = node('div', 'edges-explorer', controls);
  report.append(heading, references, coverage, layout, legend, geographyNotes, inspector, stageOptions, auditOptions);
  let features;
  let geographyNames = new Map();
  let projection;
  let visibleGroups = [];
  let selectedGroup;
  let mapRegion;
  let rankedRegion;
  let regionExchangeOrder = 'magnitude';
  let updateTimer;
  const regionName = group => geographyNames.get(group.geometry) || locationLabel(group.location) || 'Location unavailable';
  const caption = group => {
    const code = locationLabel(group.location);
    const name = regionName(group);
    return code && code !== name ? `${name} (${code})` : name;
  };
  const isUnmapped = group => !group.geometry || Boolean(features && !geographyNames.has(group.geometry));
  const score = (value, unit = assessment.results[index].unit) => `${formatFlowAmount(value)}${unit ? ' ' + unit : ''}`;
  const shown = value => value == null ? '—' : typeof value === 'number' ? formatFlowAmount(value) : value;
  const columns = ['Supplier or elementary flow', 'Supplier location', 'Consumer', 'Recorded consumer location',
    'Recorded amount', 'Amount unit', 'Factor', 'Impact', 'Match'];
  const weightedColumns = [...columns.slice(0, 6), 'Attributed country', 'Weight', 'Allocated amount', ...columns.slice(6)];
  const keyColumns = ['Supplier dataset key', 'Consumer dataset key'];
  const label = endpoint => [endpoint.name, endpoint.product ||
    (Array.isArray(endpoint.categories) ? endpoint.categories.join(' › ') : endpoint.categories)].filter(Boolean).join(' · ');
  const endpointKey = endpoint => endpoint.key ? JSON.stringify(endpoint.key) :
    endpoint.id != null ? `Brightway ID ${endpoint.id}` : '';
  const auditCells = (row, split, weighted, { showKeys = false, csv = false } = {}) => {
    const [supplier, consumer, amount] = row;
    const endpoints = audits[index].nodes;
    const source = endpoints[supplier], target = endpoints[consumer];
    const describeLocation = csv ? locationCode : locationLabel;
    const [allocated, factor, impact] = numericExchangeValues(row, split);
    const cells = [label(source), describeLocation(source.location), label(target), describeLocation(target.location),
      amount, source.unit];
    if (weighted) cells.push(describeLocation(split?.[0]), split?.[2], split && allocated);
    cells.push(factor, impact, split ? 'Weighted fallback' : factor == null ? 'Unmatched' : 'Matched');
    if (showKeys || csv) cells.push(endpointKey(source), endpointKey(target));
    if (csv) cells.push(assessment.results[index].unit);
    return cells;
  };
  const save = (name, headers, rows) => download(name, d3.csvFormatRows([headers, ...rows]), 'text/csv;charset=utf-8');
  const geographyLabel = () => modes.find(([id]) => id === mode)[1];
  const exportContext = () => [assessment.method, assessment.results[index].label, geographyLabel()];
  const regionColumns = () => mode === 'weighted' ? weightedColumns : columns;
  const csvColumns = fields => [...fields, ...keyColumns, 'Impact unit'];
  const exportRegion = button('Download selected region CSV', () => {
    if (!selectedGroup) return;
    const weighted = mode === 'weighted';
    const scope = [...exportContext(), locationCode(selectedGroup.location)];
    save('edges-region.csv', ['Method', 'Assessed reference flow', 'Geography basis', 'Geography code', ...csvColumns(regionColumns())],
      sortedExchanges(selectedGroup.rows, weighted, regionExchangeOrder).map(entry =>
        [...scope, ...entryCells(entry, weighted, { csv: true })]));
  });
  controls.append(actionGroup('Export results', [
    button('Download geographic summary CSV', () => save('edges-geographies.csv',
      ['Method', 'Assessed reference flow', 'Geography basis', 'Geography', 'Code', 'Impact', 'Unit',
        'Matched exchanges', 'Unmatched exchanges', 'Weighted country components', 'Mapping status'],
      visibleGroups.map(row => [...exportContext(), regionName(row), locationCode(row.location),
        row.impact, assessment.results[index].unit, row.matched - row.components, row.rows.length - row.matched,
        row.components, isUnmapped(row) ? 'Unmapped' : features ? 'Mapped' : '']))),
    exportRegion,
    button('Download audit CSV', () => save('regionalized-audit.csv', csvColumns(columns),
      audits[index].inventory.map(row => auditCells(row, null, false, { csv: true })))),
  ]));

  function entryCells(entry, weighted, options) {
    return weighted ? auditCells(...entry, true, options) : auditCells(entry, null, false, options);
  }

  function exchangePages(target, rows, { weighted = false, region = false } = {}) {
    target.replaceChildren();
    if (!rows.length) {
      target.append(node('p', 'empty', 'No exchanges in this view.'));
      return;
    }
    const content = node('div');
    const pagination = node('div', 'pagination');
    const count = node('span', 'muted');
    count.setAttribute('role', 'status');
    const order = node('select');
    order.append(...exchangeOrders.map(([key, label]) => new Option(label, key)));
    order.value = region ? regionExchangeOrder : 'reported';
    const showKeys = node('input');
    showKeys.type = 'checkbox';
    const tools = node('div', 'edges-exchange-tools');
    if (rows.length > 1) tools.append(settingsField('Sort exchanges', order));
    if (audits[index].nodes.some(item => item.key || item.id != null)) {
      tools.append(settingsField('Show dataset keys', showKeys));
    }
    let ordered = sortedExchanges(rows, weighted, order.value);
    let offset = 0;
    const move = (event, change) => {
      if (event.currentTarget.getAttribute('aria-disabled') === 'true') return;
      offset += change;
      renderPage();
    };
    const previous = button('Previous exchanges', event => move(event, -pageSize));
    const next = button('Next exchanges', event => move(event, pageSize));
    const renderPage = () => {
      const end = Math.min(offset + pageSize, ordered.length);
      const fields = weighted ? weightedColumns : columns;
      content.replaceChildren(table(showKeys.checked ? [...fields, ...keyColumns] : fields,
        ordered.slice(offset, end).map(entry => entryCells(entry, weighted, { showKeys: showKeys.checked }).map(shown))));
      count.textContent = `${offset + 1}–${end} of ${ordered.length.toLocaleString()}`;
      previous.setAttribute('aria-disabled', String(offset === 0));
      next.setAttribute('aria-disabled', String(end === ordered.length));
    };
    order.addEventListener('change', () => {
      if (region) regionExchangeOrder = order.value;
      ordered = sortedExchanges(rows, weighted, order.value);
      offset = 0;
      renderPage();
    });
    showKeys.addEventListener('change', renderPage);
    if (rows.length > pageSize) pagination.append(count, previous, next);
    if (tools.childElementCount) target.append(tools);
    target.append(content, pagination);
    renderPage();
  }

  function renderInspector(keepExchangePage) {
    const id = details.get(selectionScope());
    const previous = selectedGroup;
    selectedGroup = visibleGroups.find(group => group.id === id);
    exportRegion.disabled = !selectedGroup;
    inspectSelection.hidden = !selectedGroup;
    if (selectedGroup) {
      const { impact, matched, rows, components } = selectedGroup;
      const counts = exchangeCounts(matched - components, rows.length - matched, components);
      inspectorInfo.textContent = `${score(impact)} · ${counts}${isUnmapped(selectedGroup) ? ' · Unmapped' : ''}`;
    }
    if (keepExchangePage && selectedGroup?.id === previous?.id) {
      if (selectedGroup) inspector.firstElementChild.textContent = caption(selectedGroup);
      return;
    }
    const title = node('h3', '', selectedGroup ? caption(selectedGroup) : 'Region inspector');
    title.tabIndex = -1;
    inspector.replaceChildren(title);
    if (!selectedGroup) {
      inspector.append(node('p', 'muted', id == null ? 'Select a geography to inspect its applied factors.' :
        'The selected geography is outside the current filters.'));
      return;
    }
    const rows = node('div');
    inspector.append(inspectorInfo, rows);
    exchangePages(rows, selectedGroup.rows, { weighted: mode === 'weighted', region: true });
  }

  function choose(id, fromList) {
    details.set(selectionScope(), id);
    renderSelection(fromList);
    setRankedTabStop(id);
    setMapTabStop(selectedGroup?.geometry);
    writeSelection();
  }

  function writeSelection() {
    onChange({ case: index, geography: mode, region: details.get(selectionScope()) });
  }

  function renderSelection(fromList = false, keepExchangePage = false) {
    renderInspector(keepExchangePage);
    const id = details.get(selectionScope());
    for (const choice of ranked.querySelectorAll('button[data-region]')) {
      const selected = choice.dataset.region === id;
      choice.setAttribute('aria-pressed', String(selected));
      if (fromList && selected) choice.focus({ preventScroll: true });
    }
    plot.selectAll('path[data-region]')
      .classed('edges-selected', item => item.id === selectedGroup?.geometry)
      .attr('aria-pressed', item => String(item.id === selectedGroup?.geometry));
  }

  function rankedControls() {
    return [...ranked.querySelectorAll('button[data-region]')];
  }

  function setRankedTabStop(preferred = rankedRegion) {
    const choices = rankedControls();
    const current = choices.find(choice => choice.dataset.region === preferred) || choices[0];
    rankedRegion = current?.dataset.region;
    for (const choice of choices) choice.tabIndex = choice === current ? 0 : -1;
    return current;
  }

  ranked.addEventListener('keydown', event => {
    const choices = rankedControls();
    if (!choices.includes(event.target)) return;
    const next = nextRegionControl(event, choices);
    if (next) {
      setRankedTabStop(next.dataset.region);
      next.focus();
    }
  });

  function setMapTabStop(preferred = mapRegion) {
    const mapped = plot.selectAll('path[data-region]');
    const regions = mapped.data();
    mapRegion = (regions.find(item => item.id === preferred) || regions[0])?.id;
    mapped.attr('tabindex', item => item.id === mapRegion ? 0 : -1);
  }

  function drawMap() {
    if (!projection) return;
    const byShape = new Map(visibleGroups.filter(group => group.geometry).map(group => [group.geometry, group]));
    const extent = d3.max(visibleGroups, group => Math.abs(group.impact)) || 1;
    const paths = plot.selectAll('path').data(features.filter(item => !item.properties.subdivision || byShape.has(item.id)));
    paths.enter().append('path').merge(paths)
      .attr('d', projection)
      .attr('data-region', item => byShape.has(item.id) ? item.id : null)
      .attr('role', item => byShape.has(item.id) ? 'button' : null)
      .attr('aria-label', item => byShape.has(item.id) ? caption(byShape.get(item.id)) : null)
      .attr('tabindex', item => byShape.has(item.id) ? -1 : null)
      .each(function (item) {
        const group = byShape.get(item.id);
        const path = d3.select(this).attr('class', !group ? 'edges-boundary' :
          !group.matched ? 'edges-boundary edges-unmatched' :
            `edges-boundary ${group.impact < 0 ? 'edges-negative' : group.impact > 0 ? 'edges-positive' : 'edges-zero'}`);
        path.style('--intensity', group?.impact && `${20 + 72 * Math.sqrt(Math.abs(group.impact) / extent)}%`);
        path.selectAll('title').data([group ? `${caption(group)} · ${group.matched ? score(group.impact) : 'Unmatched'}` :
          item.properties.name]).join('title').text(label => label);
      })
      .on('click', (_event, item) => { if (byShape.has(item.id)) choose(byShape.get(item.id).id); })
      .on('keydown', (event, item) => {
        if (!byShape.has(item.id)) return;
        if (['Enter', ' '].includes(event.key)) {
          event.preventDefault();
          choose(byShape.get(item.id).id);
          return;
        }
        const next = nextRegionControl(event, plot.selectAll('path[data-region]').nodes());
        if (next) {
          setMapTabStop(next.getAttribute('data-region'));
          next.focus();
        }
      });
    paths.exit().remove();
    legend.replaceChildren(...[['edges-negative', score(-extent)], ['edges-zero', 'Zero'],
      ['edges-positive', score(extent)], ['edges-unmatched', 'Unmatched'], ['edges-boundary', 'No exchanges shown']]
      .map(([style, label]) => {
        const key = node('span', 'edges-legend-item', node('span', `edges-swatch ${style}`));
        key.append(label);
        return key;
      }));
  }

  function collectGeographies(term) {
    const groups = new Map();
    const subtotal = new d3.Adder();
    const weighted = mode === 'weighted';
    const { nodes, inventory, splits } = audits[index];
    let matched = 0;
    let components = 0;

    function add(row, component, endpoint, isMatch, detailMatches) {
      const location = component ? component[0] : endpoint.location;
      const id = locationKey(location);
      const geometry = (component ? component[1] : endpoint.geometry) || null;
      if (matching.value === (isMatch ? 'unmatched' : 'matched') ||
          (term && !detailMatches && !caption({ location, geometry }).toLowerCase().includes(term))) return;
      if (!groups.has(id)) groups.set(id, { id, location, geometry, matched: 0, components: 0, sum: new d3.Adder(), rows: [] });
      const group = groups.get(id);
      const impact = component ? row[2] * component[3] : row[4] ?? 0;
      group.rows.push(weighted ? [row, component] : row);
      group.matched += Number(isMatch);
      group.components += Number(Boolean(component));
      group.sum.add(impact);
      subtotal.add(impact);
    }

    for (const row of inventory) {
      const endpoint = nodes[mode === 'supplier' ? row[0] : row[1]];
      const isMatch = row[3] != null;
      matched += Number(isMatch);
      const detailMatches = term && auditCells(row).some(value => String(value ?? '').toLowerCase().includes(term));
      if (weighted && row[5] != null) {
        const split = splits[row[5]];
        components += split.length;
        for (const component of split) add(row, component, endpoint, isMatch, detailMatches);
      } else {
        add(row, null, endpoint, isMatch, detailMatches);
      }
    }
    return { groups: [...groups.values()].map(group => ({ ...group, impact: +group.sum })), subtotal: +subtotal,
      matched, unmatched: inventory.length - matched, components };
  }

  function render({ keepExchangePage = false } = {}) {
    const focused = ranked.contains(document.activeElement) ? document.activeElement.dataset.region : undefined;
    const record = assessment.results[index];
    const term = search.value.trim().toLowerCase();
    const { groups, subtotal, matched, unmatched, components } = collectGeographies(term);
    const groupSort = {
      magnitude: (a, b) => Math.abs(b.impact) - Math.abs(a.impact),
      impact: (a, b) => b.impact - a.impact,
      name: () => 0,
    };
    visibleGroups = groups.sort((a, b) => groupSort[order.value](a, b) || caption(a).localeCompare(caption(b)));
    heading.replaceChildren(node('strong', '', score(record.score)), node('span', 'muted', assessment.method || 'Regionalized method'));
    references.textContent = (record.referenceFlows || []).map(entry => [
      [shown(entry.amount), entry.unit].filter(Boolean).join(' '),
      [entry.product === entry.name ? null : entry.product, entry.name].filter(Boolean).join(' · '),
      locationLabel(entry.location), entry.database,
    ].filter(Boolean).join(' · ')).join(' + ');
    references.hidden = !references.textContent;
    coverage.textContent = matched ? exchangeCounts(matched, unmatched, components) :
      'No characterization factors applied';
    if (term || matching.value !== 'all') coverage.textContent += ` · Filtered subtotal ${score(subtotal)}`;
    const unmapped = visibleGroups.filter(group => group.matched && isUnmapped(group));
    geographyNotes.textContent = [
      unmapped.length ? `Unmapped · ${unmapped.length} locations · ${score(d3.fsum(unmapped, group => group.impact))}` : '',
      mode === 'weighted' && 'Country contributions use characterization weights supplied by edges.',
      !record.geographicAudit && 'This saved assessment retains consumer location codes. Select a location in the list to inspect its exchanges.',
    ].filter(Boolean).join(' · ');
    rankedUnit.textContent = record.unit;
    rankedUnit.hidden = !record.unit;
    const choices = visibleGroups.map(group => {
      const choice = button('', () => choose(group.id, true), 'edges-region-choice');
      choice.dataset.region = group.id;
      const name = node('span', 'edges-region-name', caption(group));
      if (isUnmapped(group)) name.append(' ', node('span', 'edges-unmapped', 'Unmapped'));
      choice.append(name, node('span', 'edges-region-value', group.matched ? score(group.impact, '') : 'Unmatched'));
      return choice;
    });
    ranked.replaceChildren(...choices);
    if (!visibleGroups.length) ranked.append(node('p', 'empty', 'No geographies match these filters.'));
    if (auditOptions.open && !keepExchangePage) exchangePages(audit, audits[index].inventory);
    stages.replaceChildren(record.matchingStages?.length
      ? table(['Matching stage', 'Biosphere matches', 'Technosphere matches'], record.matchingStages.map(stage =>
        [stage.strategy.replace(/^map_/, '').replaceAll('_', ' '), stage.new_biosphere_matches, stage.new_technosphere_matches]))
      : node('p', 'muted', 'This assessment has no matching-stage counts.'));
    drawMap();
    renderSelection(false, keepExchangePage);
    const rank = setRankedTabStop(focused ?? selectedGroup?.id ?? rankedRegion);
    if (focused != null) (rank || ranked).focus({ preventScroll: true });
    setMapTabStop(selectedGroup?.geometry || mapRegion);
  }

  function updateGeography() {
    for (const option of geography.options) {
      option.disabled = !canUse(index, option.value);
      option.hidden = option.value === 'weighted' && option.disabled;
    }
    geography.value = mode;
    render();
    writeSelection();
  }

  resultCase.addEventListener('change', () => {
    index = Number(resultCase.value);
    mode = lastMode.get(index) || defaultMode(index);
    updateGeography();
  });
  geography.addEventListener('change', () => {
    mode = geography.value;
    lastMode.set(index, mode);
    updateGeography();
  });
  for (const control of [matching, order]) control.addEventListener('change', render);
  search.addEventListener('input', () => {
    clearTimeout(updateTimer);
    updateTimer = setTimeout(render, 120);
  });
  auditOptions.addEventListener('toggle', () => { if (auditOptions.open) exchangePages(audit, audits[index].inventory); });
  boundaries ??= import('./edges-boundaries.js').then(module => module.default);
  boundaries.then(land => {
    features = land.features;
    geographyNames = new Map(features.filter(item => item.id).map(item => [item.id, item.properties.name]));
    projection = d3.geoPath(d3.geoEqualEarth().fitExtent([[15, 12], [835, 417]],
      { type: 'FeatureCollection', features: features.filter(item => !item.properties.subdivision) }));
    mapStatus.hidden = true;
    render({ keepExchangePage: true });
  }).catch(() => { mapStatus.textContent = 'Map boundaries are unavailable. Use the ranked geographies list.'; });
  updateGeography();
  return report;
}
