const dimensions = [['models', 'IAM models'], ['pathways', 'Pathways'], ['years', 'Years'], ['regions', 'IAM regions']];
const familyNames = { regular: 'Regular LCIA', edges: 'edges' };
const numeric = value => Number.isFinite(value) ? String(value) : '—';
const unique = values => [...new Set(values)];
const identity = parts => JSON.stringify(parts);

function disclosure(node, label, content) {
  const detail = node('details', 'pathways-disclosure');
  detail.append(node('summary', '', label), content);
  return detail;
}

function filled(node, tag, style, children) {
  const element = node(tag, style);
  element.append(...children);
  return element;
}

function selector(node, field, label, options) {
  const select = node('select');
  setOptions(node, select, options);
  return { select, field: field(label, select) };
}

function setOptions(node, select, options) {
  const previous = select.value;
  select.replaceChildren(...options.map(([value, label]) => {
    const option = node('option', '', label);
    option.value = value;
    return option;
  }));
  if (options.some(([value]) => String(value) === previous)) select.value = previous;
}

function checkbox(node, label, selected, change) {
  const input = node('input');
  input.type = 'checkbox';
  input.checked = selected;
  input.addEventListener('change', () => change(input.checked));
  const control = node('label', 'pathways-check', input);
  control.append(label instanceof Node ? label : node('span', '', label));
  return control;
}

function demandUnit(units = []) {
  if (!units.length || (units.length === 1 && !units[0])) return 'Demand unit unavailable';
  if (units.length > 1) return 'Mixed demand units · ' + units.map(unit => unit || 'unspecified').join(', ');
  return units[0];
}

export function pathwaysSetup(inspection, ui) {
  const { node, button, field, panel, runner, runAssessment } = ui;
  const { summary, methodDetails, edges, release } = inspection.result;
  const variables = new Set();
  const scope = dimensions.map(() => new Set());
  const selectedMethods = { regular: new Set(), edges: new Set() };
  const catalogues = { regular: methodDetails, edges: edges.methods };
  const byVariable = d3.group(summary.combinations, row => row[4]);
  let family = 'regular';
  let running = false;
  const form = node('form', 'pathways-setup');
  const grid = node('div', 'pathways-setup-grid');
  const variablesBody = node('div', 'pathways-card-body');
  const variableSearch = node('input');
  variableSearch.type = 'search';
  const selectedVariables = node('div', 'pathways-chips');
  selectedVariables.setAttribute('aria-label', 'Selected scenario variables');
  const variableList = node('div', 'pathways-picker');
  variableList.setAttribute('role', 'group');
  variableList.setAttribute('aria-label', 'Scenario variables');
  variablesBody.append(field('Search scenario variables', variableSearch), selectedVariables, variableList);
  const scenarioBody = node('div', 'pathways-card-body');
  const preset = node('div', 'pathways-preset');
  const presetVariable = selector(node, field, 'Comparison variable', summary.variables.map(value => [value, value]));
  const presetModel = selector(node, field, 'Comparison IAM model', []);
  const presetRegion = selector(node, field, 'Comparison IAM region', []);
  const presetPreview = node('p', 'muted');
  const applyPreset = button('Use comparison scope', () => {
    const matches = presetRows();
    if (!matches.length) return;
    variables.clear();
    variables.add(presetVariable.select.value);
    scope.forEach((selection, index) => {
      selection.clear();
      matches.forEach(row => selection.add(row[index]));
    });
    renderVariables();
    renderScope();
  });
  preset.append(presetVariable.field, presetModel.field, presetRegion.field, presetPreview, applyPreset);
  const filters = node('div', 'pathways-filters');
  const combinationReview = node('div', 'pathways-card-body');
  const review = disclosure(node, 'Review available combinations', combinationReview);
  const reviewSearch = node('input');
  reviewSearch.type = 'search';
  const reviewRows = node('div', 'pathways-combinations');
  combinationReview.append(field('Filter available combinations', reviewSearch), reviewRows);
  scenarioBody.append(disclosure(node, 'Comparison preset', preset), filters, review);
  const methodsBody = node('div', 'pathways-card-body');
  const methodsToolbar = node('div', 'pathways-tools');
  const familySwitch = node('div', 'task-choices');
  familySwitch.setAttribute('role', 'group');
  familySwitch.setAttribute('aria-label', 'Method family');
  const familyButtons = Object.entries(familyNames).map(([key, label]) => {
    const control = button(label, () => { family = key; renderMethods(); renderReview(); });
    familySwitch.append(control);
    return [key, control];
  });
  const methodSearch = node('input');
  methodSearch.type = 'search';
  const selectedMethodList = node('div', 'pathways-chips');
  selectedMethodList.setAttribute('aria-label', 'Selected impact categories');
  const methodList = node('div', 'pathways-picker pathways-methods');
  methodList.setAttribute('role', 'group');
  methodList.setAttribute('aria-label', 'Impact categories');
  const compatibility = node('p', 'pathways-compatibility');
  compatibility.setAttribute('role', 'status');
  methodsToolbar.append(familySwitch, field('Search impact categories', methodSearch));
  methodsBody.append(methodsToolbar, compatibility, selectedMethodList, methodList);
  const scopeStatus = node('p', 'pathways-scope-total');
  scopeStatus.setAttribute('role', 'status');
  const selectionDetails = node('p', 'muted');
  const submittedScope = node('p', 'muted');
  grid.append(panel('Scenario variables', variablesBody), panel('Scenario scope', scenarioBody));
  form.append(grid, panel('Impact categories', methodsBody), filled(node, 'div', 'pathways-run-scope', [scopeStatus, selectionDetails, submittedScope]));
  const { run, stop, status } = runner(form, 'Run assessment');
  stop.hidden = true;

  function variableChoice(value, checked) {
    if (checked) variables.add(value);
    else variables.delete(value);
    renderSelectedVariables();
    renderScope();
  }

  function renderSelectedVariables() {
    selectedVariables.replaceChildren(...[...variables].map(value => button('Remove ' + value, () => {
      variableChoice(value, false);
      renderVariables();
      variableSearch.focus();
    })));
  }

  function renderVariables() {
    const query = variableSearch.value.trim().toLocaleLowerCase();
    const matches = summary.variables.filter(value => value.toLocaleLowerCase().includes(query));
    variableList.replaceChildren(...matches.map(value => {
      const count = byVariable.get(value)?.length || 0;
      const body = filled(node, 'span', 'pathways-choice-label', [
        node('strong', '', value),
        node('small', 'muted', demandUnit(summary.variableUnits[value]) + ' · ' + count + ' available'),
      ]);
      return checkbox(node, body, variables.has(value), checked => variableChoice(value, checked));
    }));
    if (!matches.length) variableList.append(node('p', 'empty', 'No matching scenario variables.'));
    renderSelectedVariables();
  }

  function presetRows() {
    return (byVariable.get(presetVariable.select.value) || [])
      .filter(row => row[0] === presetModel.select.value && row[3] === presetRegion.select.value);
  }

  function updatePreset() {
    const rows = byVariable.get(presetVariable.select.value) || [];
    setOptions(node, presetModel.select, unique(rows.map(row => row[0])).map(value => [value, value]));
    setOptions(node, presetRegion.select, unique(rows.filter(row => row[0] === presetModel.select.value)
      .map(row => row[3])).map(value => [value, value]));
    const matches = presetRows();
    presetPreview.textContent = matches.length
      ? unique(matches.map(row => row[1])).join(', ') + ' · ' + unique(matches.map(row => row[2])).sort((a, b) => a - b).join(', ')
        + ' · ' + matches.length + ' combinations'
      : 'No scenario combinations for this preset.';
    applyPreset.disabled = !matches.length;
  }

  function variableRows() {
    return [...variables].flatMap(variable => byVariable.get(variable) || []);
  }

  function availableRows() {
    return variableRows().filter(includedInScope);
  }

  function includedInScope(row) {
    return scope.every((selection, index) => selection.has(row[index]));
  }

  function renderScope() {
    const rows = variableRows();
    filters.replaceChildren(...dimensions.map(([, label], index) => {
      const options = unique(rows.map(row => row[index])).sort((a, b) => typeof a === 'number' ? a - b : a.localeCompare(b));
      for (const item of scope[index]) if (!options.includes(item)) scope[index].delete(item);
      const choices = node('div', 'pathways-filter-list');
      const selection = scope[index];
      const heading = label + ' · ';
      const detail = disclosure(node, heading + selection.size + ' selected', choices);
      const controls = options.map(item => checkbox(node, String(item), selection.has(item), checked => {
        if (checked) selection.add(item);
        else selection.delete(item);
        detail.firstElementChild.textContent = heading + selection.size + ' selected';
        renderReview();
      }));
      if (options.length > 1) choices.append(button('Select all ' + label.toLocaleLowerCase(), () => {
        for (const control of controls) {
          const input = control.firstElementChild;
          if (!input.checked) input.click();
        }
      }));
      choices.append(...controls);
      if (!options.length) choices.append(node('p', 'muted', 'Choose a scenario variable.'));
      return detail;
    }));
    renderReview();
  }

  function updateSelectedMethods() {
    selectedMethodList.replaceChildren(...catalogues[family].filter(method => selectedMethods[family].has(method))
      .map(method => button('Remove ' + method.label, () => {
        selectedMethods[family].delete(method);
        renderMethods();
        renderReview();
        methodSearch.focus();
      })));
  }

  function renderMethods() {
    for (const [key, control] of familyButtons) control.setAttribute('aria-pressed', key === family);
    const query = methodSearch.value.trim().toLocaleLowerCase();
    const methods = catalogues[family].filter(method => method.label.toLocaleLowerCase().includes(query));
    methodList.replaceChildren(...methods.map(method => checkbox(node, filled(node, 'span', 'pathways-choice-label', [
      node('strong', '', method.label), node('small', 'muted', method.unit || 'Impact unit unavailable'),
    ]), selectedMethods[family].has(method), checked => {
      if (checked) selectedMethods[family].add(method);
      else selectedMethods[family].delete(method);
      updateSelectedMethods();
      renderReview();
    })));
    if (!methods.length && catalogues[family].length) methodList.append(node('p', 'empty', 'No matching impact categories.'));
    methodList.hidden = !catalogues[family].length;
    updateSelectedMethods();
  }

  function renderCombinationReview() {
    if (!review.open) return;
    const query = reviewSearch.value.trim().toLocaleLowerCase();
    const rows = variableRows();
    const matches = rows.filter(row => row.join(' ').toLocaleLowerCase().includes(query));
    reviewRows.replaceChildren();
    if (!matches.length) {
      reviewRows.append(node('p', 'muted', rows.length ? 'No matching combinations.' : 'Choose a scenario variable.'));
      return;
    }
    const display = matches.slice(0, 100).map(row => {
      return [...row, includedInScope(row) ? 'Included' : 'Available'];
    });
    reviewRows.append(ui.table(['IAM model', 'Pathway', 'Year', 'IAM region', 'Variable', 'Run scope'], display));
    if (matches.length > display.length) {
      reviewRows.append(node('p', 'muted', 'Showing 100 of ' + matches.length + ' combinations. Filter to review more.'));
    }
  }

  function renderReview() {
    const rows = availableRows();
    const methodCount = selectedMethods[family].size;
    const missing = unique(rows.map(row => row[0])).filter(model => !edges.models.includes(model));
    const blocker = family === 'edges' ? edges.blocker || (missing.length
      ? 'The runtime has no edges topology for ' + missing.join(', ') + '.' : '') : '';
    compatibility.textContent = family === 'edges' ? blocker ||
      'Bundled static edges methods · ecoinvent ' + release : '';
    compatibility.hidden = family !== 'edges';
    scopeStatus.textContent = rows.length.toLocaleString() + ' scenario combinations · ' + methodCount + ' impact categories';
    selectionDetails.textContent = rows.length ? dimensions.map(([, label], index) =>
      label + ' · ' + [...scope[index]].join(', ')).join('  |  ') : 'Choose variables and a scenario scope to include assessable combinations.';
    run.disabled = running || !rows.length || !methodCount || Boolean(blocker);
    renderCombinationReview();
  }

  for (const control of [presetVariable, presetModel, presetRegion]) control.select.addEventListener('change', updatePreset);
  variableSearch.addEventListener('input', renderVariables);
  methodSearch.addEventListener('input', renderMethods);
  reviewSearch.addEventListener('input', renderCombinationReview);
  review.addEventListener('toggle', renderCombinationReview);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (run.disabled || running) return;
    const selection = Object.fromEntries(dimensions.map(([key], index) => [key, [...scope[index]]]));
    const submitted = { inspection: inspection.id, family, ...selection, variables: [...variables],
      methods: [...selectedMethods[family]].map(method => method.id) };
    submittedScope.textContent = 'Submitted ' + availableRows().length + ' combinations · ' + familyNames[family];
    running = true;
    try { await runAssessment(submitted, status, run, stop); }
    finally { running = false; renderReview(); }
  });
  updatePreset();
  renderVariables();
  renderScope();
  renderMethods();
  return panel('Assessment inputs', form);
}

function outcomesPanel(assessment, ui) {
  const { node, button, table } = ui;
  const outcomes = assessment.outcomes;
  const problems = outcomes.filter(item => item.status !== 'computed');
  if (!problems.length) return null;
  const title = assessment.status === 'partial' ? 'Partial assessment' : 'Assessment produced no computed results';
  const summary = ['computed', 'skipped', 'failed'].map(status =>
    outcomes.filter(outcome => outcome.status === status).length + ' ' + status).join(' · ');
  const rows = node('div', 'pathways-combinations');
  const navigation = node('div', 'pathways-tools');
  let start = 0;
  const pageSize = 50;
  const count = node('span', 'muted');
  const previous = button('Previous outcomes', () => { start -= pageSize; render(); });
  const next = button('Next outcomes', () => { start += pageSize; render(); });
  function render() {
    const end = Math.min(problems.length, start + pageSize);
    rows.replaceChildren(table(['IAM model', 'Pathway', 'Year', 'IAM region', 'Variable', 'Outcome', 'Reason'],
      problems.slice(start, end).map(item => [...item.combination, item.status, item.reason])));
    count.textContent = (start + 1) + '–' + end + ' of ' + problems.length;
    previous.disabled = start === 0;
    next.disabled = end === problems.length;
  }
  navigation.append(previous, next, count);
  navigation.hidden = problems.length <= pageSize;
  render();
  return ui.panel(title, filled(node, 'div', 'pathways-card-body', [node('p', '', summary), rows, navigation]));
}

export function pathwaysResults(result, ui) {
  const { node, field, panel, table, download, initial = {}, saveChart } = ui;
  const assessment = result.assessment;
  const layout = node('div', 'results-stack pathways-results');
  const report = outcomesPanel(assessment, ui);
  if (report) layout.append(report);
  const data = result.tables[0];
  if (!data) return layout;
  const rowsByPoint = d3.group(data.rows.map(row => Object.fromEntries(data.columns.map((key, index) => [key, row[index]]))),
    row => identity([row.model, row.scenario, row.year, row.region, row.variable]), row => row.impact_category);
  const cases = d3.group(assessment.outcomes, ({ combination: [model, , , region, variable] }) => identity([model, region, variable]));
  const chronology = d3.group(assessment.calendar, ([model, , , region]) => identity([model, region]));
  const { scope, methods } = assessment;
  const firstComputed = assessment.outcomes.find(outcome => outcome.status === 'computed')?.combination;
  const defaultScope = firstComputed ? { model: firstComputed[0], region: firstComputed[3], variable: firstComputed[4] } : {};
  const tools = node('div', 'pathways-chart-controls');
  const controls = [
    ['variable', 'Scenario variable', scope.variables.map(value => [value, value])],
    ['category', 'Impact category', methods.map(item => [item.category, item.label])],
    ['model', 'IAM model', scope.models.map(value => [value, value])],
    ['region', 'IAM region', scope.regions.map(value => [value, value])],
  ].map(([key, label, choices]) => {
    const control = selector(node, field, label, choices);
    const value = choices.some(([option]) => option === initial[key]) ? initial[key] : defaultScope[key];
    if (value !== undefined) control.select.value = value;
    tools.append(control.field);
    return [key, control.select];
  });
  const note = node('p', 'muted');
  const plot = node('div', 'pathways-plot');
  const plotDescription = node('p', 'muted pathways-chart-note', 'Gaps mark years without computed results.');
  const pointPanel = node('div', 'pathways-point');
  const pointControl = selector(node, field, 'Inspect pathway and year', []);
  const evidence = node('div', 'pathways-point-content');
  evidence.setAttribute('role', 'region');
  evidence.setAttribute('aria-label', 'Selected point breakdown');
  pointPanel.append(pointControl.field, evidence);
  const body = filled(node, 'div', 'pathways-card-body', [tools, note, plot, plotDescription, pointPanel]);
  layout.append(panel('Pathway comparison', body));

  const original = node('dl', 'output-metadata');
  const entries = [
    ['Method family', familyNames[assessment.family]], ['ecoinvent release', assessment.release],
    ['Scenario variables', scope.variables.map(value => value + ' · ' + demandUnit(assessment.variableUnits[value])).join(', ')],
    ...dimensions.map(([key, label]) => [label, scope[key].join(', ')]),
    ['Impact categories', methods.map(method => [method.label, method.unit].filter(Boolean).join(' · ')).join(', ')],
  ];
  if (assessment.package) entries.unshift(['Package', assessment.package]);
  entries.forEach(([label, value]) => original.append(node('dt', '', label), node('dd', '', value)));
  layout.append(disclosure(node, 'Original assessment inputs', original));

  const exact = node('div', 'pathways-card-body');
  const exactDisclosure = disclosure(node, 'Exact results table', exact);
  exactDisclosure.addEventListener('toggle', () => {
    if (exactDisclosure.open && !exact.firstChild) {
      exact.append(ui.resultTable({ tables: [{ ...data, columns: ['Activity category', 'Scenario variable', 'Year', 'IAM region',
        'Inventory location', 'IAM model', 'Pathway', 'Impact category', 'Impact'] }] }));
    }
  });
  if (result.parquetOutput) {
    const exports = node('div', 'pathways-tools');
    exports.append(download(result.parquetOutput, 'pathways-results.parquet'));
    layout.append(exports);
  }
  layout.append(exactDisclosure);

  let selected = Array.isArray(initial.point) ? initial.point : null;
  let points = [];
  let pointMarks;
  let activeUnit = '';
  const selectedScope = () => Object.fromEntries(controls.map(([key, select]) => [key, select.value]));
  const save = () => saveChart?.({ ...selectedScope(), point: selected });
  let moveFocus = () => {};

  function renderEvidence() {
    const point = points.find(item => item.key === identity(selected));
    pointMarks?.attr('aria-pressed', item => item === point).classed('selected', item => item === point);
    pointControl.select.value = point?.key || '';
    evidence.replaceChildren();
    if (!point) return;
    const unit = activeUnit ? ' ' + activeUnit : '';
    const total = filled(node, 'p', 'pathways-point-total', [node('strong', '', numeric(point.value) + unit),
      node('span', 'muted', point.pathway + ' · ' + point.year)]);
    const breakdowns = node('div', 'pathways-breakdowns');
    for (const [key, label] of [['act_category', 'Activity category'], ['location', 'Inventory location']]) {
      const grouped = d3.rollups(point.rows, group => d3.fsum(group, row => row.impact), row => row[key])
        .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
      const column = key === 'act_category' && assessment.classificationSystem ? label + ' (' + assessment.classificationSystem + ')' : label;
      const content = grouped.length ? table([column, activeUnit || 'Impact'], grouped.map(([name, value]) => [name, numeric(value)]))
        : node('p', 'muted', 'No nonzero contributions.');
      breakdowns.append(filled(node, 'section', 'pathways-breakdown', [node('h3', '', label), content]));
    }
    evidence.append(total, breakdowns);
  }

  function selectPoint(point, focus = false) {
    selected = point ? [point.pathway, point.year] : null;
    renderEvidence();
    if (focus) moveFocus(point);
    save();
  }

  function render() {
    const { model, region, variable, category } = selectedScope();
    const method = methods.find(item => item.category === category);
    activeUnit = method?.unit || '';
    note.textContent = [method?.label, activeUnit ? 'Impact unit ' + activeUnit : 'Impact unit unavailable',
      'Demand unit ' + demandUnit(assessment.variableUnits[variable])].filter(Boolean).join(' · ');
    const matching = cases.get(identity([model, region, variable])) || [];
    const yearExtent = d3.extent(scope.years);
    const calendar = unique([
      ...scope.years,
      ...(chronology.get(identity([model, region])) || []).filter(row => row[2] >= yearExtent[0] && row[2] <= yearExtent[1])
        .map(row => row[2]),
    ]).sort((a, b) => a - b);
    const perPathway = d3.group(matching, item => item.combination[1]);
    const series = scope.pathways.map((pathway, index) => {
      const byYear = d3.index(perPathway.get(pathway) || [], item => item.combination[2]);
      return {
        pathway, index, values: calendar.map(year => {
          const outcome = byYear.get(year);
          if (outcome?.status !== 'computed') return { year, pathway, value: null };
          const rows = rowsByPoint.get(identity(outcome.combination))?.get(category) || [];
          return { year, pathway, rows, value: d3.fsum(rows, row => row.impact), index, key: identity([pathway, year]) };
        }),
      };
    });
    points = series.flatMap(item => item.values.filter(point => point.value !== null));
    if (selected && !points.some(point => point.key === identity(selected))) selected = null;
    setOptions(node, pointControl.select, [['', 'Choose a point'], ...points.map(point =>
      [point.key, point.pathway + ' · ' + point.year + ' · ' + numeric(point.value) + (activeUnit ? ' ' + activeUnit : '')])]);
    pointPanel.hidden = !points.length;
    plotDescription.hidden = !points.length;
    plot.replaceChildren();
    pointMarks = undefined;
    if (points.length) {
      ({ pointMarks, moveFocus } = comparisonPlot(plot, series, calendar, points, activeUnit, selectPoint, ui));
    } else plot.append(node('p', 'empty', 'No computed results for this chart scope.'));
    renderEvidence();
  }

  pointControl.select.addEventListener('change', () => selectPoint(points.find(point => point.key === pointControl.select.value)));
  controls.forEach(([, select]) => select.addEventListener('change', () => { render(); save(); }));
  render();
  return layout;
}

function comparisonPlot(container, series, years, points, unit, selectPoint, { node }) {
  const width = 880;
  const height = 320;
  const margin = { top: 22, right: 24, bottom: 41, left: 82 };
  const yearsDomain = d3.extent(years);
  if (yearsDomain[0] === yearsDomain[1]) {
    yearsDomain[0] -= 1;
    yearsDomain[1] += 1;
  }
  const min = Math.min(0, d3.min(points, point => point.value));
  const max = Math.max(0, d3.max(points, point => point.value));
  const x = d3.scaleLinear(yearsDomain, [margin.left, width - margin.right]);
  const y = d3.scaleLinear(min === max ? [-1, 1] : [min, max], [height - margin.bottom, margin.top]).nice();
  const svg = d3.select(container).append('svg').attr('viewBox', [0, 0, width, height]).attr('role', 'group')
    .attr('aria-label', 'Signed pathway impacts by year' + (unit ? ' · ' + unit : ''));
  const grid = svg.append('g').attr('aria-hidden', true);
  grid.append('g').attr('class', 'pathways-grid-lines').attr('transform', 'translate(' + margin.left + ',0)')
    .call(d3.axisLeft(y).ticks(5).tickSize(-(width - margin.left - margin.right)).tickFormat(''));
  grid.append('line').attr('class', 'pathways-zero').attr('x1', margin.left).attr('x2', width - margin.right)
    .attr('y1', y(0)).attr('y2', y(0));
  grid.append('g').attr('class', 'pathways-axis').attr('transform', 'translate(' + margin.left + ',0)')
    .call(d3.axisLeft(y).ticks(5).tickSize(0).tickPadding(9).tickFormat(d3.format('~s')));
  const tickValues = years.length <= 9 ? years : years.filter((_, index) => index % Math.ceil(years.length / 8) === 0 || index === years.length - 1);
  grid.append('g').attr('class', 'pathways-axis').attr('transform', 'translate(0,' + (height - margin.bottom) + ')')
    .call(d3.axisBottom(x).tickValues(tickValues).tickFormat(d3.format('d')).tickSize(4).tickPadding(8));
  const color = index => 'var(--pathway-series-' + (index % 6) + ')';
  const dash = index => ['none', '7 4', '2 4', '10 4 2 4'][Math.floor(index / 6) % 4];
  const line = d3.line().defined(point => point.value !== null).x(point => x(point.year)).y(point => y(point.value));
  svg.append('g').attr('aria-hidden', true).selectAll('path').data(series).join('path')
    .attr('class', 'pathways-line').attr('data-pathway', item => item.pathway).attr('d', item => line(item.values))
    .attr('stroke', item => color(item.index)).attr('stroke-dasharray', item => dash(item.index));
  const label = point => point.pathway + ' · ' + point.year + ' · ' + numeric(point.value) + (unit ? ' ' + unit : '');
  const pointMarks = svg.append('g').selectAll('g').data(points).join('g').attr('class', 'pathways-chart-point')
    .attr('transform', point => 'translate(' + x(point.year) + ',' + y(point.value) + ')')
    .attr('role', 'button').attr('tabindex', 0).attr('aria-label', label)
    .style('--point-color', point => color(point.index));
  const moveFocus = point => pointMarks.filter(item => item === point).node()?.focus();
  pointMarks.append('circle').attr('class', 'pathways-point-hit').attr('r', 13);
  pointMarks.append('circle').attr('class', 'pathways-point-marker').attr('r', 5);
  pointMarks.append('title').text(label);
  pointMarks.on('click', (event, point) => { event.currentTarget.focus(); selectPoint(point); })
    .on('keydown', (event, point) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        selectPoint(point);
      } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        const samePathway = points.filter(item => item.pathway === point.pathway);
        const next = samePathway[samePathway.indexOf(point) + (event.key === 'ArrowLeft' ? -1 : 1)];
        if (next) selectPoint(next, true);
      }
    });

  const legend = node('ul', 'pathways-legend');
  for (const item of series) {
    const row = node('li', '', item.pathway);
    row.style.setProperty('--series-color', color(item.index));
    if (dash(item.index) !== 'none') row.classList.add('dashed');
    if (!item.values.some(point => point.value !== null)) row.append(node('span', 'muted', ' · no results'));
    legend.append(row);
  }
  container.append(legend);
  return { pointMarks, moveFocus };
}
