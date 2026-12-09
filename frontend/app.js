const FONT = 'Inter, "Segoe UI", system-ui, sans-serif';
const WIDE_CHARTS = new Set(["distributions", "correlation", "categories"]);
const CHART_ORDER = ["missing", "trend", "distributions", "correlation", "categories"];
const PLOT_CONFIG = {
  responsive: true,
  displayModeBar: false,
  displaylogo: false,
  scrollZoom: false,
};

// Deployed instances have an ephemeral filesystem, so hosted uploads are sent
// again with every analysis request instead of relying on server-side state.
const HOSTED = !["localhost", "127.0.0.1"].includes(window.location.hostname);

const state = {
  datasets: [],
  activeId: null,
  profile: null,
  preview: null,
  report: null,
  file: null,
  gemini: false,
};

const el = {
  status: document.getElementById("status"),
  fileInput: document.getElementById("file-input"),
  dropzone: document.getElementById("dropzone"),
  demoButton: document.getElementById("demo-button"),
  datasetList: document.getElementById("dataset-list"),
  datasetEmpty: document.getElementById("dataset-empty"),
  qualityPanel: document.getElementById("quality-panel"),
  qualityList: document.getElementById("quality-list"),
  empty: document.getElementById("empty-state"),
  workspace: document.getElementById("workspace"),
  name: document.getElementById("dataset-name"),
  meta: document.getElementById("dataset-meta"),
  deleteButton: document.getElementById("delete-button"),
  metrics: document.getElementById("metrics"),
  chartGrid: document.getElementById("chart-grid"),
  schema: document.getElementById("schema-table"),
  preview: document.getElementById("preview-table"),
  correlations: document.getElementById("correlation-list"),
  targetNote: document.getElementById("target-note"),
  question: document.getElementById("question"),
  askForm: document.getElementById("ask-form"),
  askButton: document.getElementById("ask-button"),
  askHint: document.getElementById("ask-hint"),
  answer: document.getElementById("answer"),
  suggestions: document.getElementById("suggestions"),
  reportButton: document.getElementById("report-button"),
  reportActions: document.getElementById("report-actions"),
  reportOutput: document.getElementById("report-output"),
  downloadButton: document.getElementById("download-button"),
};

let chartObserver = null;

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch (error) {
      // Keep the HTTP status when the response is not JSON.
    }
    throw new Error(detail);
  }
  if (response.status === 204) return null;
  return response.json();
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function number(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return new Intl.NumberFormat().format(value);
}

function decimal(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function cell(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return escapeHtml(JSON.stringify(value));
  return escapeHtml(value);
}

function setStatus(text, kind = "") {
  el.status.textContent = text;
  el.status.className = `status ${kind}`.trim();
}

function onlineStatus() {
  return state.gemini ? "API online · Gemini ready" : "API online · local analyst";
}

function table(headers, rows) {
  const head = headers.map((name) => `<th>${escapeHtml(name)}</th>`).join("");
  const body = rows
    .map(
      (row) =>
        `<tr>${row.map((value) => `<td>${cell(value)}</td>`).join("")}</tr>`
    )
    .join("");
  return `<thead><tr>${head}</tr></thead><tbody>${body}</tbody>`;
}

function resizeCharts() {
  if (!window.Plotly) return;
  el.chartGrid.querySelectorAll(".chart").forEach((node) => {
    if (node.data) window.Plotly.Plots.resize(node);
  });
}

function tab(name) {
  document.querySelectorAll(".tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.tab === name);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.hidden = panel.id !== `tab-${name}`;
  });
  if (name === "overview") {
    window.setTimeout(resizeCharts, 30);
  }
}

function showWorkspace() {
  el.empty.hidden = true;
  el.workspace.hidden = false;
}

function showEmpty() {
  state.activeId = null;
  state.profile = null;
  state.preview = null;
  state.report = null;
  el.workspace.hidden = true;
  el.empty.hidden = false;
  el.qualityPanel.hidden = true;
}

function resetAnalysis() {
  el.answer.hidden = true;
  el.answer.innerHTML = "";
  el.question.value = "";
  el.reportOutput.hidden = true;
  el.reportOutput.textContent = "";
  el.reportActions.hidden = true;
  state.report = null;
}

function renderDatasetList() {
  el.datasetList.innerHTML = state.datasets
    .map(
      (dataset) => `
        <button type="button" class="dataset-item" data-id="${escapeHtml(dataset.id)}">
          <span class="dataset-item-name">${escapeHtml(dataset.name)}</span>
          <span class="dataset-item-meta">${number(dataset.rows)} rows · ${
            dataset.columns
          } cols</span>
        </button>`
    )
    .join("");

  el.datasetEmpty.hidden = state.datasets.length > 0;
  el.datasetList.hidden = state.datasets.length === 0;
}

async function loadDatasets(preferredId = null) {
  state.datasets = await api("/api/datasets");
  const ids = state.datasets.map((dataset) => dataset.id);

  // On serverless hosts the list call can hit a different instance than the
  // one that created the dataset. Fetch the preferred dataset directly so the
  // bundled demo still opens.
  if (preferredId && !ids.includes(preferredId)) {
    try {
      const dataset = await api(`/api/datasets/${preferredId}`);
      state.datasets.unshift(dataset);
      ids.unshift(dataset.id);
    } catch (error) {
      // Fall back to the listed datasets.
    }
  }

  renderDatasetList();

  if (!ids.length) {
    showEmpty();
    return;
  }

  const nextId =
    preferredId && ids.includes(preferredId)
      ? preferredId
      : state.activeId && ids.includes(state.activeId)
        ? state.activeId
        : ids[0];

  await selectDataset(nextId);
}

async function selectDataset(datasetId) {
  if (!datasetId) return;
  if (HOSTED && state.file && datasetId === state.activeId && state.profile) {
    showWorkspace();
    renderDataset();
    return;
  }
  state.file = null;
  state.activeId = datasetId;

  el.datasetList.querySelectorAll(".dataset-item").forEach((button) => {
    button.classList.toggle("active", button.dataset.id === datasetId);
  });

  showWorkspace();
  resetAnalysis();
  setStatus("Loading dataset...");

  try {
    const [profile, preview] = await Promise.all([
      api(`/api/datasets/${datasetId}/profile`),
      api(`/api/datasets/${datasetId}/preview?limit=50`),
    ]);
    state.profile = profile;
    state.preview = preview;
    renderDataset();
    setStatus(onlineStatus(), "online");
  } catch (error) {
    setStatus("Could not load dataset", "error");
    el.answer.hidden = false;
    el.answer.innerHTML = `<div class="error-box">${escapeHtml(error.message)}</div>`;
  }
}

function renderDataset() {
  const profile = state.profile;
  if (!profile) return;
  const dataset = profile.dataset;

  el.name.textContent = dataset.name;
  el.meta.textContent = `${number(dataset.rows)} rows · ${dataset.columns} columns · ${
    dataset.filename
  } · uploaded ${new Date(dataset.uploaded_at).toLocaleDateString()}`;

  el.metrics.innerHTML = [
    ["Rows", number(dataset.rows)],
    ["Columns", number(dataset.columns)],
    ["Quality", `${decimal(profile.quality_score)}/100`],
    ["Missing", `${decimal(profile.missing_pct)}%`],
    ["Duplicates", number(profile.duplicate_rows)],
  ]
    .map(
      ([label, value]) =>
        `<div class="metric"><span>${label}</span><strong>${value}</strong></div>`
    )
    .join("");

  renderQuality(profile.quality_issues);
  renderCharts(profile.charts);

  el.schema.innerHTML = table(
    ["Column", "Type", "Missing", "Unique", "Example"],
    profile.columns.map((column) => [
      column.name,
      column.kind,
      `${decimal(column.missing_pct)}%`,
      number(column.unique),
      column.examples[0] || "",
    ])
  );

  if (profile.correlations.length) {
    el.correlations.innerHTML = `<div class="table-wrap"><table>${table(
      ["A", "B", "r"],
      profile.correlations.map((pair) => [pair.left, pair.right, decimal(pair.value)])
    )}</table></div>`;
  } else {
    el.correlations.textContent = "No strong numeric relationships were found.";
  }

  el.targetNote.textContent = profile.target_candidates.length
    ? `Possible target columns: ${profile.target_candidates.join(", ")}`
    : "";

  const previewColumns = state.preview?.columns || [];
  const previewRows = state.preview?.rows || [];
  el.preview.innerHTML = table(
    previewColumns,
    previewRows.map((row) => previewColumns.map((column) => row[column]))
  );
}

function renderQuality(issues) {
  el.qualityPanel.hidden = false;
  if (!issues.length) {
    el.qualityList.innerHTML = `<p class="muted">No material quality issues were found.</p>`;
    return;
  }

  el.qualityList.innerHTML = issues
    .map(
      (issue) => `
        <div class="issue ${escapeHtml(issue.level)}">
          <strong>${escapeHtml(issue.title)}</strong>
          <span>${escapeHtml(issue.detail)}</span>
        </div>`
    )
    .join("");
}

function themedAxis(axis) {
  const source = axis && typeof axis === "object" ? axis : {};
  let title = source.title;
  if (title) {
    const text = typeof title === "object" ? title.text : title;
    title = { text, font: { family: FONT, color: "#8a9bb0", size: 12 } };
  }

  return {
    ...source,
    title,
    gridcolor: "rgba(148, 163, 184, 0.12)",
    zerolinecolor: "rgba(148, 163, 184, 0.18)",
    linecolor: "rgba(148, 163, 184, 0.22)",
    tickfont: { ...(source.tickfont || {}), family: FONT, color: "#8a9bb0", size: 11 },
  };
}

function themedLayout(chart) {
  const base = chart.figure.layout || {};
  const titleText = typeof base.title === "object" ? base.title.text : base.title;

  const layout = {
    ...base,
    autosize: true,
    template: "plotly_dark",
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: FONT, color: "#c3d0e0", size: 12 },
    colorway: ["#4c9aff", "#2dd4bf", "#fbbf24", "#fb7185", "#a78bfa", "#34d399"],
    hovermode: "closest",
    bargap: 0.22,
    title: titleText
      ? { text: titleText, font: { family: FONT, color: "#e8eef7", size: 14 } }
      : undefined,
    xaxis: themedAxis(base.xaxis),
    yaxis: themedAxis(base.yaxis),
    legend: { ...(base.legend || {}), font: { family: FONT, color: "#c3d0e0", size: 11 } },
    hoverlabel: {
      bgcolor: "#0f1621",
      bordercolor: "#2b3d54",
      font: { family: FONT, color: "#e8eef7" },
    },
    margin: base.margin || { l: 55, r: 25, t: 55, b: 45 },
  };

  delete layout.width;
  if (chart.id === "correlation") layout.height = 460;
  if (chart.id === "trend") layout.height = 340;
  return layout;
}

function renderCharts(charts) {
  if (chartObserver) {
    chartObserver.disconnect();
    chartObserver = null;
  }

  el.chartGrid.querySelectorAll(".chart").forEach((node) => {
    if (window.Plotly) window.Plotly.purge(node);
  });
  el.chartGrid.innerHTML = "";

  if (!charts.length) {
    el.chartGrid.innerHTML = `<div class="panel muted">No overview charts were generated.</div>`;
    return;
  }

  const ordered = [...charts].sort(
    (left, right) =>
      (CHART_ORDER.indexOf(left.id) + 1 || 99) - (CHART_ORDER.indexOf(right.id) + 1 || 99)
  );

  const halfCharts = ordered.filter((chart) => !WIDE_CHARTS.has(chart.id));
  const loneHalfId =
    halfCharts.length % 2 === 1 ? halfCharts[halfCharts.length - 1].id : null;

  chartObserver =
    "ResizeObserver" in window
      ? new ResizeObserver((entries) => {
          entries.forEach((entry) => {
            const plot = entry.target.querySelector(".chart");
            if (plot && plot.data) window.Plotly.Plots.resize(plot);
          });
        })
      : null;

  ordered.forEach((chart, index) => {
    const wide = WIDE_CHARTS.has(chart.id) || chart.id === loneHalfId;
    const card = document.createElement("article");
    card.className = `chart-card${wide ? " wide" : ""}`;
    card.dataset.chart = chart.id;

    const title = document.createElement("h3");
    title.textContent = chart.title;

    const plot = document.createElement("div");
    plot.className = "chart";
    plot.id = `chart-${index}`;

    card.append(title, plot);
    el.chartGrid.appendChild(card);

    if (!window.Plotly) {
      plot.innerHTML = `<p class="muted">Chart library did not load.</p>`;
      return;
    }

    window.Plotly.newPlot(
      plot,
      chart.figure.data || [],
      themedLayout(chart),
      PLOT_CONFIG
    )
      .then(() => {
        window.Plotly.Plots.resize(plot);
        chartObserver?.observe(card);
      })
      .catch(() => {
        plot.innerHTML = `<p class="muted">This chart could not be rendered.</p>`;
      });
  });
}

function renderAnswer(result) {
  const mode = result.mode === "gemini" ? "Gemini" : "Local analysis";
  const modeClass = result.mode === "gemini" ? "" : " local";
  const localNote =
    result.mode === "local"
      ? `<div class="local-note"><strong>Local analyst.</strong> Gemini is not configured on this deployment, so this reply uses the built-in fallback. Add <code>GEMINI_API_KEY</code> to enable conversational answers.</div>`
      : "";

  const insights = result.insights.length
    ? `<ul class="plain">${result.insights
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join("")}</ul>`
    : "";

  const caveats = result.caveats.length
    ? `<div><strong>Caveats</strong><ul class="plain">${result.caveats
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join("")}</ul></div>`
    : "";

  const charts = result.execution.charts.length
    ? `<div class="chart-strip">${result.execution.charts
        .map(
          (url) =>
            `<a href="${escapeHtml(url)}" target="_blank" rel="noreferrer"><img src="${escapeHtml(
              url
            )}" alt="Analysis chart" /></a>`
        )
        .join("")}</div>`
    : "";

  const tables = result.execution.tables
    .map(
      (resultTable) => `
        <details>
          <summary>${escapeHtml(resultTable.name)} (${resultTable.rows.length} rows)</summary>
          <div class="table-wrap"><table>${table(
            resultTable.columns,
            resultTable.rows.map((row) =>
              resultTable.columns.map((column) => row[column])
            )
          )}</table></div>
        </details>`
    )
    .join("");

  const code = result.code
    ? `<details>
         <summary>Generated pandas code</summary>
         <pre><code>${escapeHtml(result.code)}</code></pre>
       </details>`
    : "";

  const plan = result.plan.length
    ? `<details>
         <summary>Analysis plan</summary>
         <ol>${result.plan.map((step) => `<li>${escapeHtml(step)}</li>`).join("")}</ol>
       </details>`
    : "";

  const failure =
    !result.execution.success && result.execution.error
      ? `<div class="error-box">
           <strong>The analysis could not be completed.</strong>
           <details>
             <summary>Technical details</summary>
             <pre>${escapeHtml(result.execution.error)}</pre>
           </details>
         </div>`
      : "";

  el.answer.hidden = false;
  el.answer.innerHTML = `
    <article class="panel">
      <div class="answer-head">
        <h2>${escapeHtml(result.question)}</h2>
        <span class="badge${modeClass}">${mode}</span>
      </div>
      ${localNote}
      <p class="answer-summary">${escapeHtml(result.summary)}</p>
      ${insights}
      ${caveats}
      ${failure}
      ${tables}
      ${charts}
      ${plan}
      ${code}
    </article>`;
}

async function askQuestion() {
  const question = el.question.value.trim();
  if (question.length < 2 || !state.activeId) return;

  el.askButton.disabled = true;
  el.askButton.innerHTML = `<span class="spinner"></span>Running`;
  el.askHint.textContent = "Writing code and reading the output...";
  el.answer.hidden = false;
  el.answer.innerHTML = `<div class="panel muted"><span class="spinner"></span>Running the analysis...</div>`;

  try {
    let result;
    if (HOSTED && state.file) {
      const form = new FormData();
      form.append("file", state.file);
      form.append("question", question);
      result = await api("/api/stateless/ask", { method: "POST", body: form });
    } else {
      result = await api(`/api/datasets/${state.activeId}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
      });
    }
    renderAnswer(result);
  } catch (error) {
    el.answer.innerHTML = `<div class="error-box">${escapeHtml(error.message)}</div>`;
  } finally {
    el.askButton.disabled = false;
    el.askButton.textContent = "Run analysis";
    el.askHint.textContent = "The agent will write and run code.";
  }
}

function setupSuggestions() {
  const examples = [
    "Give me a complete EDA overview.",
    "Which columns have missing values?",
    "Show the strongest correlations.",
    "Where are the outliers?",
    "Compare the main metric across groups.",
  ];

  el.suggestions.innerHTML = examples
    .map(
      (text) =>
        `<button type="button" class="suggestion" data-question="${escapeHtml(text)}">${escapeHtml(
          text
        )}</button>`
    )
    .join("");

  el.suggestions.addEventListener("click", (event) => {
    const button = event.target.closest(".suggestion");
    if (!button) return;
    el.question.value = button.dataset.question;
    el.question.focus();
  });
}

async function uploadFile(file) {
  if (!file) return;

  const form = new FormData();
  form.append("file", file);

  el.fileInput.disabled = true;
  setStatus(`Uploading ${file.name}...`);
  try {
    if (HOSTED) {
      const result = await api("/api/stateless/profile", {
        method: "POST",
        body: form,
      });
      state.file = file;
      state.datasets = [result.dataset];
      state.activeId = result.dataset.id;
      state.profile = result.profile;
      state.preview = result.preview;
      renderDatasetList();
      showWorkspace();
      resetAnalysis();
      renderDataset();
    } else {
      const dataset = await api("/api/datasets", { method: "POST", body: form });
      await loadDatasets(dataset.id);
    }
    setStatus(onlineStatus(), "online");
  } catch (error) {
    setStatus("Upload failed", "error");
    window.alert(error.message);
  } finally {
    el.fileInput.disabled = false;
    el.fileInput.value = "";
  }
}

async function generateReport() {
  if (!state.activeId) return;

  el.reportButton.disabled = true;
  el.reportButton.innerHTML = `<span class="spinner"></span>Generating`;
  el.reportActions.hidden = true;
  el.reportOutput.hidden = true;

  try {
    let result;
    if (HOSTED && state.file) {
      const form = new FormData();
      form.append("file", state.file);
      result = await api("/api/stateless/report", { method: "POST", body: form });
    } else {
      result = await api(`/api/datasets/${state.activeId}/report`, {
        method: "POST",
      });
    }
    state.report = result.markdown;
    el.reportOutput.textContent = result.markdown;
    el.reportOutput.hidden = false;
    el.reportActions.hidden = false;
  } catch (error) {
    el.reportOutput.textContent = error.message;
    el.reportOutput.hidden = false;
  } finally {
    el.reportButton.disabled = false;
    el.reportButton.textContent = "Generate report";
  }
}

function downloadReport() {
  if (!state.report) return;

  const dataset = state.datasets.find((item) => item.id === state.activeId);
  const label = (dataset?.name || "dataset")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");

  const blob = new Blob([state.report], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `eda-report-${label || state.activeId}.md`;
  link.click();
  URL.revokeObjectURL(url);
}

function setupEvents() {
  document.querySelectorAll(".tab").forEach((button) => {
    button.addEventListener("click", () => tab(button.dataset.tab));
  });

  el.datasetList.addEventListener("click", (event) => {
    const button = event.target.closest(".dataset-item");
    if (button) selectDataset(button.dataset.id);
  });
  el.fileInput.addEventListener("change", () => uploadFile(el.fileInput.files[0]));
  el.askForm.addEventListener("submit", (event) => {
    event.preventDefault();
    askQuestion();
  });

  ["dragenter", "dragover"].forEach((eventName) => {
    el.dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      el.dropzone.classList.add("dragging");
    });
  });

  ["dragleave", "drop"].forEach((eventName) => {
    el.dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      el.dropzone.classList.remove("dragging");
    });
  });

  el.dropzone.addEventListener("drop", (event) => {
    uploadFile(event.dataTransfer.files[0]);
  });

  el.demoButton.addEventListener("click", async () => {
    el.demoButton.disabled = true;
    setStatus("Loading sample...");
    try {
      const dataset = await api("/api/datasets/demo", { method: "POST" });
      await loadDatasets(dataset.id);
      setStatus(onlineStatus(), "online");
    } catch (error) {
      setStatus("Could not load sample", "error");
      window.alert(error.message);
    } finally {
      el.demoButton.disabled = false;
    }
  });

  el.deleteButton.addEventListener("click", async () => {
    if (!state.activeId) return;
    if (!window.confirm("Delete this dataset and its charts?")) return;

    try {
      if (HOSTED) {
        state.file = null;
        state.activeId = null;
        state.datasets = [];
        renderDatasetList();
        showEmpty();
      } else {
        await api(`/api/datasets/${state.activeId}`, { method: "DELETE" });
        state.activeId = null;
        await loadDatasets();
      }
    } catch (error) {
      window.alert(error.message);
    }
  });

  el.reportButton.addEventListener("click", generateReport);
  el.downloadButton.addEventListener("click", downloadReport);
  window.addEventListener("resize", resizeCharts);
}

async function init() {
  setupEvents();
  setupSuggestions();

  try {
    const health = await api("/api/health");
    state.gemini = Boolean(health && health.gemini);
    setStatus(onlineStatus(), "online");
  } catch (error) {
    setStatus("API offline", "error");
    return;
  }

  try {
    await loadDatasets();
  } catch (error) {
    setStatus("Could not load datasets", "error");
  }
}

init();
