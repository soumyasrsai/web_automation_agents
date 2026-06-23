/* ── Enterprise UI Automation Frontend ──────────────────────────────────────── */

const API = window.location.origin;

// ── Global state ───────────────────────────────────────────────────────────────
let currentConfig  = null;
let partialConfig  = null;
let currentSession = null;
let sseSource      = null;
let feedItems      = [];

// Flow Plan state (populated when user clicks "Build Agent Config" in agentic mode)
let currentFlowPlan = null;
let currentFlowId   = null;

// Input mode tracking
let activeTabMode    = 'natural'; // 'natural' | 'json'
let currentInputType = 'form';   // 'form'    | 'ai'

// Form page counter (structured form mode)
let formPageCount = 0;

// Edit form internal counter
let _editPageCount = 0;

// ── Execution Mode ─────────────────────────────────────────────────────────────
// 'traditional' | 'agentic' | 'hybrid' | '' (none selected)
let executionMode = '';

// ── Init ───────────────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  checkHealth();
  setInterval(checkHealth, 30000);
  initFormPages(); // Seed the structured form with one page block
  // Default: Traditional selected
  const trad = document.getElementById('modeTraditional');
  if (trad) { trad.checked = true; handleModeChange(); }
});

async function checkHealth() {
  try {
    const r = await fetch(`${API}/api/health`);
    const d = await r.json();
    const dot = document.querySelector('.llm-dot');
    const txt = document.getElementById('llmStatus');
    if (d.llm === 'groq') {
      dot.className = 'llm-dot active';
      txt.textContent = 'Groq Active';
    } else {
      dot.className = 'llm-dot stub';
      txt.textContent = 'Stub Mode';
    }
  } catch {}
}

// ── Execution Mode Selector ────────────────────────────────────────────────────

function handleModeChange() {
  const tradChecked   = document.getElementById('modeTraditional')?.checked;
  const agentChecked  = document.getElementById('modeAgentic')?.checked;
  const hybridBanner  = document.getElementById('hybridBanner');
  const noneHint      = document.getElementById('modeNoneHint');
  const cardTrad      = document.getElementById('modeCardTraditional');
  const cardAgent     = document.getElementById('modeCardAgentic');

  // Determine mode
  if (tradChecked && agentChecked)  executionMode = 'hybrid';
  else if (tradChecked)             executionMode = 'traditional';
  else if (agentChecked)            executionMode = 'agentic';
  else                              executionMode = '';

  // Card highlight
  if (cardTrad)  cardTrad.classList.toggle('mode-card-active', tradChecked);
  if (cardAgent) cardAgent.classList.toggle('mode-card-active', agentChecked);

  // Hybrid banner
  if (hybridBanner) hybridBanner.style.display = (executionMode === 'hybrid') ? '' : 'none';
  if (noneHint)     noneHint.style.display      = (executionMode === '')      ? '' : 'none';

  // Show/hide input sections
  const inputCard    = document.querySelector('.input-card');
  const analyzeBtn   = document.querySelector('[onclick="parseInput()"]');
  const tabs         = document.querySelector('.input-mode-tabs');
  const subTabs      = document.querySelector('.input-type-selector');

  if (executionMode === 'agentic') {
    // Agent-only: show agent form, hide traditional tabs
    if (tabs)    tabs.style.display    = 'none';
    if (subTabs) subTabs.style.display = 'none';
    document.getElementById('mode-natural').style.display = 'none';
    document.getElementById('mode-json').style.display    = 'none';
    document.getElementById('mode-agent').style.display   = '';
    if (analyzeBtn) analyzeBtn.innerHTML = '<span>Build Agent Config</span><span>→</span>';
  } else if (executionMode === 'hybrid') {
    // Hybrid: show traditional form AND agent goal box stacked
    if (tabs)    tabs.style.display    = '';
    if (subTabs) subTabs.style.display = '';
    setMode(activeTabMode);          // restore tab state
    document.getElementById('mode-agent').style.display = '';
    if (analyzeBtn) analyzeBtn.innerHTML = '<span>Analyze Input</span><span>→</span>';
  } else if (executionMode === 'traditional') {
    // Traditional only: existing UI
    if (tabs)    tabs.style.display    = '';
    if (subTabs) subTabs.style.display = '';
    setMode(activeTabMode);
    document.getElementById('mode-agent').style.display = 'none';
    if (analyzeBtn) analyzeBtn.innerHTML = '<span>Analyze Input</span><span>→</span>';
  } else {
    // Nothing selected — hide input card content
    document.getElementById('mode-agent').style.display = 'none';
  }

  // Reset config card when mode changes
  if (currentConfig || partialConfig) {
    currentConfig = null; partialConfig = null;
    const card = document.getElementById('configCard');
    if (card) card.style.display = 'none';
  }
}

function fillAgentExample(type) {
  const examples = {
    login: {
      url:  'https://the-internet.herokuapp.com/login',
      goal: 'Login with the provided credentials and verify the secure area page loads successfully',
      data: '{"username": "tomsmith", "password": "SuperSecretPassword!"}',
    },
    register: {
      url:  'https://demoqa.com/automation-practice-form',
      goal: 'Fill in the practice form with the provided test data and submit it',
      data: '{"first_name": "John", "last_name": "Doe", "email": "john.doe@test.com", "mobile": "1234567890"}',
    },
    ecommerce: {
      url:  'https://www.saucedemo.com',
      goal: 'Login, add the first product to the cart, proceed to checkout, and verify the order summary',
      data: '{"username": "standard_user", "password": "secret_sauce"}',
    },
  };
  const ex = examples[type];
  if (!ex) return;
  const el = id => document.getElementById(id);
  if (el('agentUrl'))      el('agentUrl').value      = ex.url;
  if (el('agentGoal'))     el('agentGoal').value     = ex.goal;
  if (el('agentTestData')) el('agentTestData').value = ex.data;
}

// ── View Routing ───────────────────────────────────────────────────────────────

function showView(name) {
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
  document.getElementById(`view-${name}`).classList.add('active');
  document.querySelector(`[data-view="${name}"]`).classList.add('active');
  if (name === 'sessions' || name === 'reports') { loadSessions(); if (name === 'sessions') loadSavedFlows(); }
}

// ── Input Mode (natural / json tabs) ──────────────────────────────────────────

function setMode(mode) {
  activeTabMode = mode;
  document.getElementById('mode-natural').style.display = mode === 'natural' ? '' : 'none';
  document.getElementById('mode-json').style.display    = mode === 'json'    ? '' : 'none';
  document.querySelectorAll('.tab-btn').forEach((btn, i) => {
    btn.classList.toggle('active', (i === 0 && mode === 'natural') || (i === 1 && mode === 'json'));
  });
}

// ── Natural Language Sub-mode (form / ai) ─────────────────────────────────────

function setInputType(type) {
  currentInputType = type;
  document.getElementById('input-form-mode').style.display = type === 'form' ? '' : 'none';
  document.getElementById('input-ai-mode').style.display   = type === 'ai'   ? '' : 'none';
  document.getElementById('inputTypeForm').classList.toggle('active', type === 'form');
  document.getElementById('inputTypeAI').classList.toggle('active', type === 'ai');
}

// ── Structured Form: page blocks ──────────────────────────────────────────────

function initFormPages() {
  formPageCount = 0;
  const pagesDiv = document.getElementById('formPages');
  if (pagesDiv) pagesDiv.innerHTML = '';
  addFormPage();
}

function addFormPage() {
  const pagesDiv = document.getElementById('formPages');
  if (!pagesDiv) return;
  const idx = formPageCount++;
  const block = document.createElement('div');
  block.className = 'page-block';
  block.id = `fp_block_${idx}`;
  block.innerHTML = `
    <div class="page-block-header">
      <span class="page-block-title">Page ${idx + 1}</span>
      ${idx > 0
        ? `<button class="btn-remove-page" onclick="removeFormPage(${idx})">✕ Remove</button>`
        : ''}
    </div>
    <div class="cred-row">
      <div class="field-group">
        <label class="field-label">Page Name <span class="field-hint">optional</span></label>
        <input type="text" id="fp_name_${idx}" class="input-sm input-full"
               value="${idx === 0 ? 'Page1' : 'Page' + (idx + 1)}" placeholder="LoginPage">
      </div>
      <div class="field-group">
        <label class="field-label">Page URL <span class="field-hint">optional — full URL or /path</span></label>
        <input type="text" id="fp_url_${idx}" class="input-sm input-full"
               placeholder="https://demoqa.com/register  or  /register">
      </div>
    </div>
    <div class="field-group">
      <label class="field-label">Test Steps <span class="field-hint">— one per line</span></label>
      <textarea id="fp_steps_${idx}" class="textarea-main" rows="5"
        placeholder="enter first name&#10;enter last name&#10;enter username&#10;enter password&#10;click Register button"></textarea>
    </div>
    <div class="field-group">
      <label class="field-label">Test Data <span class="field-hint">— JSON (optional)</span></label>
      <textarea id="fp_data_${idx}" class="textarea-main mono" rows="2"
        placeholder='{"first_name": "John", "email": "user@test.com"}'></textarea>
    </div>
    <div class="field-group">
      <label class="field-label">Custom Scenarios <span class="field-hint">— one per line, e.g. "test_duplicate_email"</span></label>
      <textarea id="fp_custom_scenarios_${idx}" class="textarea-main mono" rows="2"
        placeholder="test_duplicate_email — submit form with already-registered email&#10;test_weak_password — enter a single-character password"></textarea>
    </div>`;
  pagesDiv.appendChild(block);
}

function removeFormPage(idx) {
  const el = document.getElementById(`fp_block_${idx}`);
  if (el) el.remove();
}

// ── Quick Examples ─────────────────────────────────────────────────────────────

function fillExample(type) {
  setMode('natural');
  setInputType('ai'); // Examples are prose → AI parse mode
  const examples = {
    demoqa:    'Go to https://demoqa.com/login, enter username tomsmith and password SuperSecretPassword!, click the Login button, then verify dashboard loads.',
    internet:  'Navigate to https://the-internet.herokuapp.com/login. Enter username tomsmith, password SuperSecretPassword!. Click the Login button. Verify success message appears saying "You logged into a secure area!".',
    multipage: 'Go to https://the-internet.herokuapp.com/login. Enter username tomsmith and password SuperSecretPassword!. Click Login. Then navigate to https://the-internet.herokuapp.com/checkboxes. Check the first checkbox. Verify both checkboxes state. Then go to https://the-internet.herokuapp.com/dropdown. Select Option 2 from the dropdown.'
  };
  document.getElementById('naturalInput').value = examples[type] || '';
}

// ── Parse Input — routes to correct handler ────────────────────────────────────

async function parseInput() {
  if (!executionMode) {
    toast('Please select an execution mode first', 'error'); return;
  }
  if (executionMode === 'agentic') {
    _parseAgentMode();
    return;
  }
  if (executionMode === 'hybrid') {
    // Hybrid: validate both sections, merge into one config
    _parseHybridMode();
    return;
  }
  // Traditional
  if (activeTabMode === 'json') {
    await _parseJsonMode();
    return;
  }
  if (currentInputType === 'form') {
    _parseStructuredForm();
  } else {
    await _parseAIText();
  }
}

// Agent mode: call LLM endpoint to enrich goal, then show editable preview
async function _parseAgentMode() {
  const url      = (document.getElementById('agentUrl')?.value      || '').trim();
  const goal     = (document.getElementById('agentGoal')?.value     || '').trim();
  const dataRaw  = (document.getElementById('agentTestData')?.value || '').trim();
  const username = (document.getElementById('agentUsername')?.value  || '').trim();
  const password = (document.getElementById('agentPassword')?.value  || '').trim();

  if (!url)  { toast('Please enter a Start URL', 'error');  return; }
  if (!goal) { toast('Please describe the Agent goal', 'error'); return; }

  let testData = {};
  if (dataRaw) {
    try { testData = JSON.parse(dataRaw); }
    catch { toast('Invalid JSON in Test Data', 'error'); return; }
  }
  const credentials = (username || password) ? { username, password } : {};

  const btn = document.querySelector('[onclick="parseInput()"]');
  btn.innerHTML = '<span>Processing with AI...</span><span>✦</span>';
  btn.disabled  = true;

  try {
    const r = await fetch(`${API}/api/flow/parse`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, goal, credentials, test_data: testData }),
    });
    const data = await r.json();
    btn.innerHTML = '<span>Build Agent Config</span><span>→</span>';
    btn.disabled  = false;

    if (data.error) { toast(data.error, 'error'); return; }

    // Backend wraps result in { flow_plan: {...} }
    const plan = data.flow_plan || data;

    // Store flow plan state
    currentFlowPlan = plan;
    currentFlowId   = plan.flow_id;
    currentConfig   = {
      start_url:      url,
      credentials,
      goal,
      execution_mode: 'agentic',
      _isFlowPlan:    true,
      _flowId:        plan.flow_id,
    };
    partialConfig = null;

    _renderFlowPlanTree(plan);

    document.getElementById('configCard').style.display            = '';
    document.getElementById('configStatus').textContent            = '✓ Ready';
    document.getElementById('configStatus').className              = 'badge-success';
    document.getElementById('missingFieldsSection').style.display  = 'none';
    document.getElementById('configEditSection').style.display     = 'none';
    // Hide the generic "Start Automation Pipeline" button — flow tree has its own Run button
    document.getElementById('configActions').style.display         = 'none';

    // Hide top-level edit button — use per-node Edit buttons in the tree instead
    const editBtn = document.getElementById('editConfigBtn');
    if (editBtn) editBtn.style.display = 'none';

    const pageCount = (plan.nodes || []).filter(n => n.type === 'page').length;
    const total     = (plan.nodes || []).length;
    toast(`Flow plan ready — ${pageCount} pages · ${total} nodes`, 'success');
  } catch (e) {
    btn.innerHTML = '<span>Build Agent Config</span><span>→</span>';
    btn.disabled  = false;
    toast('Failed to build flow plan: ' + e.message, 'error');
  }
}

function _renderAgentConfigPreview(cfg) {
  const el = document.getElementById('configPreview');
  el.innerHTML = `
    <div class="config-url">🌐 ${escapeHtml(cfg.start_url)}</div>
    ${cfg.credentials?.username ? `
    <div class="config-url" style="color:var(--text-muted)">
      👤 ${escapeHtml(cfg.credentials.username)} / ${'•'.repeat(8)}
    </div>` : ''}
    <div class="agent-goal-preview">
      <div class="agent-goal-label">🤖 Agent Goal</div>
      <div class="agent-goal-text">${escapeHtml(cfg.goal)}</div>
    </div>
    ${cfg.test_data && Object.keys(cfg.test_data).length > 0 ? `
    <div class="test-data-pill" style="margin-top:0.5rem">
      📋 Test data: ${Object.keys(cfg.test_data).join(', ')}
    </div>` : ''}
    <div class="mode-preview-badge">
      <span class="mode-badge badge-ai">AUTONOMOUS AGENT</span>
    </div>`;
}

function _renderAgentEnrichedPreview(data) {
  const cfg = data.config;
  const el  = document.getElementById('configPreview');
  const llmTag = data.llm_used
    ? '<span class="llm-enrich-badge">✦ AI Enriched</span>'
    : '<span class="llm-enrich-badge stub">Heuristic</span>';

  const flowHtml = (data.expected_flow || []).length > 0 ? `
    <div class="flow-preview">
      <div class="flow-label">Expected Page Flow</div>
      <div class="flow-steps">
        ${(data.expected_flow).map((f, i) => `
          <span class="flow-step">${escapeHtml(f.replace(/_page$/, '').replace(/_/g, ' '))}</span>
          ${i < data.expected_flow.length - 1 ? '<span class="flow-arrow">→</span>' : ''}
        `).join('')}
      </div>
    </div>` : '';

  const stepsHtml = (data.suggested_steps || []).length > 0 ? `
    <div class="steps-preview">
      <div class="steps-label">Agent Execution Plan (${data.suggested_steps.length} steps)</div>
      <ol class="steps-list">
        ${data.suggested_steps.map(s => `<li>${escapeHtml(s)}</li>`).join('')}
      </ol>
    </div>` : '';

  const fieldsHtml = (data.required_fields || []).length > 0 ? `
    <div class="test-data-pill" style="margin-top:0.5rem">
      📋 Required fields: ${data.required_fields.map(escapeHtml).join(', ')}
    </div>` : '';

  el.innerHTML = `
    <div class="config-url">🌐 ${escapeHtml(cfg.start_url)}</div>
    ${cfg.credentials?.username ? `
    <div class="config-url" style="color:var(--text-muted)">
      👤 ${escapeHtml(cfg.credentials.username)} / ${'•'.repeat(8)}
    </div>` : ''}
    <div class="agent-goal-preview">
      <div class="agent-goal-label">🤖 Agent Goal ${llmTag}</div>
      <div class="agent-goal-text">${escapeHtml(data.enriched_goal || cfg.goal)}</div>
    </div>
    ${flowHtml}
    ${stepsHtml}
    ${fieldsHtml}
    <div class="mode-preview-badge" style="margin-top:0.75rem">
      <span class="mode-badge badge-ai">AUTONOMOUS AGENT</span>
    </div>`;
}

// ── Flow Plan Tree ─────────────────────────────────────────────────────────────

function _renderFlowPlanTree(flowPlan) {
  const el    = document.getElementById('configPreview');
  const nodes = flowPlan.nodes || [];
  const pages   = nodes.filter(n => n.type === 'page').length;
  const linkers = nodes.filter(n => n.type === 'linker').length;

  let treeHtml = '';
  let pageIdx  = 0;
  for (const node of nodes) {
    if (node.type === 'page') {
      pageIdx++;
      treeHtml += _fpPageHtml(node, pageIdx);
    } else if (node.type === 'linker') {
      treeHtml += _fpLinkerHtml(node);
    }
  }

  el.innerHTML = `
    <div class="fp-header">
      <div class="fp-header-left">
        <span class="fp-title">◈ Multi-Page Flow Plan</span>
        <span class="fp-count-badge">${pages} Pages · ${linkers} Linkers</span>
      </div>
      <div class="fp-url">🌐 ${escapeHtml(flowPlan.start_url || '')}</div>
    </div>
    <div class="fp-tree" id="fpTree">${treeHtml}</div>
    <div class="fp-add-bar">
      <button class="fp-add-btn" onclick="_addFlowNode('page')">➕ Add Page</button>
      <button class="fp-add-btn fp-add-linker" onclick="_addFlowNode('linker')">⟶ Add Linker</button>
    </div>
    <div class="fp-run-bar">
      <div class="fp-run-info">
        <strong>${pages} pages</strong> · ${nodes.length} total nodes ·
        Flow <code>${escapeHtml(flowPlan.flow_id || '')}</code>
      </div>
      <div class="fp-run-options">
        <label class="fp-run-opt-label">
          <input type="checkbox" id="fpOptE2E">
          E2E golden path only
        </label>
        <label class="fp-run-opt-label">
          <input type="checkbox" id="fpOptVideo">
          Record video
        </label>
      </div>
      <div class="fp-run-btns">
        <button class="btn-run-flow" onclick="_runFlowPlan(false)">
          ▶ Run Full Suite
          <span class="fp-page-count">${pages}P</span>
        </button>
        <button class="btn-run-e2e" onclick="_runFlowPlan(true)">
          ⚡ E2E Golden Path
        </button>
      </div>
    </div>`;
}

function _fpPageHtml(node, pageNum) {
  const steps    = node.steps || [];
  const maxShow  = 8;
  const shown    = steps.slice(0, maxShow);
  const tdKeys   = Object.keys(node.test_data || {});
  const custScen = node.custom_scenarios || [];

  const stepsHtml = shown.map((s, i) => {
    const ac  = `fp-action-${(s.action || 'click').toLowerCase()}`;
    const exp = s.expected_after ? s.expected_after.trim() : '';
    return `<div class="fp-step-row">
      <span class="fp-step-num">${i + 1}.</span>
      <span class="fp-action ${ac}">${escapeHtml(s.action || 'click')}</span>
      <span class="fp-step-target">${escapeHtml(s.target || '')}</span>
      ${s.value ? `<span class="fp-step-value">${escapeHtml(s.value)}</span>` : ''}
      ${exp ? `<span class="fp-exp-badge" title="Expected: ${escapeAttr(exp)}">✓</span>` : ''}
    </div>`;
  }).join('');

  const moreHtml = steps.length > maxShow
    ? `<div class="fp-more-steps">+${steps.length - maxShow} more steps…</div>` : '';

  const tdHtml = tdKeys.length
    ? `<div class="fp-meta-row">
         <span class="fp-td-badge">📋 ${tdKeys.map(escapeHtml).join(' · ')}</span>
       </div>` : '';

  // Custom scenarios badge — list up to 3 titles then "+N more"
  let custScenHtml = '';
  if (custScen.length > 0) {
    const preview = custScen.slice(0, 3).map(s =>
      escapeHtml(typeof s === 'string' ? s : (s.title || s.name || ''))
    ).join(' · ');
    const more = custScen.length > 3 ? ` <span class="fp-cs-more">+${custScen.length - 3} more</span>` : '';
    custScenHtml = `<div class="fp-meta-row fp-custom-scen-row">
      <span class="fp-cs-badge">🎯 ${custScen.length} custom scenario${custScen.length !== 1 ? 's' : ''}</span>
      <span class="fp-cs-preview">${preview}${more}</span>
    </div>`;
  }

  return `<div class="fp-page" id="fpNode_${escapeAttr(node.id)}">
    <div class="fp-node-header">
      <span class="fp-badge fp-badge-page">Page ${pageNum}</span>
      <span class="fp-node-name">${escapeHtml(node.name)}</span>
      <div class="fp-node-actions">
        <button class="fp-edit-btn" onclick="_editFlowNode('${node.id}')">✎ Edit</button>
        <button class="fp-del-btn"  onclick="_removeFlowNode('${node.id}')">🗑</button>
      </div>
    </div>
    ${node.description ? `<div class="fp-desc">${escapeHtml(node.description)}</div>` : ''}
    <div class="fp-steps">${stepsHtml}${moreHtml}</div>
    ${tdHtml}
    ${custScenHtml}
  </div>`;
}

function _fpLinkerInner(node) {
  const steps = node.steps || [];
  const stepsHtml = steps.map((s, i) => {
    const ac  = `fp-action-${(s.action || 'click').toLowerCase()}`;
    const exp = s.expected_after ? s.expected_after.trim() : '';
    return `<div class="fp-step-row">
      <span class="fp-step-num">${i + 1}.</span>
      <span class="fp-action ${ac}">${escapeHtml(s.action || 'click')}</span>
      <span class="fp-step-target">${escapeHtml(s.target || '')}</span>
      ${exp ? `<span class="fp-exp-badge" title="Expected: ${escapeAttr(exp)}">✓</span>` : ''}
    </div>`;
  }).join('');

  return `
    <div class="fp-node-header">
      <span class="fp-badge fp-badge-linker">Linker</span>
      <span class="fp-node-name">${escapeHtml(node.name)}</span>
      <div class="fp-node-actions">
        <button class="fp-edit-btn" onclick="_editFlowNode('${node.id}')">✎ Edit</button>
        <button class="fp-del-btn"  onclick="_removeFlowNode('${node.id}')">🗑</button>
      </div>
    </div>
    <div class="fp-linker-meta">${escapeHtml(node.from_page || '')} → ${escapeHtml(node.to_page || '')}</div>
    <div class="fp-steps">${stepsHtml}</div>
    ${node.url_signal
      ? `<div class="fp-meta-row"><span class="fp-url-signal">${escapeHtml(node.url_signal)}</span></div>`
      : ''}`;
}

function _fpLinkerHtml(node) {
  return `
    <div class="fp-linker-wrap">
      <div class="fp-connector"></div>
      <div class="fp-linker" id="fpNode_${escapeAttr(node.id)}">${_fpLinkerInner(node)}</div>
      <div class="fp-connector"></div>
    </div>`;
}

function _editFlowNode(nodeId) {
  if (!currentFlowPlan) return;
  const node = currentFlowPlan.nodes.find(n => n.id === nodeId);
  if (!node) return;
  const card = document.getElementById(`fpNode_${nodeId}`);
  if (!card) return;

  const isPage    = node.type === 'page';
  const stepsJson = JSON.stringify(node.steps || [], null, 2);
  const tdJson    = JSON.stringify(node.test_data || {}, null, 2);

  // Custom scenarios: stored as array of strings or dicts — show as plain text, one per line
  const rawCustScen = node.custom_scenarios || [];
  const custScenText = rawCustScen.map(s =>
    typeof s === 'string' ? s : (s.title || s.description || s.name || JSON.stringify(s))
  ).join('\n');
  const custTdJson = JSON.stringify(node.custom_test_data || {}, null, 2);

  card.innerHTML = `
    <div class="fp-edit-form">
      <div class="fp-edit-title">${isPage ? 'Edit Page Node' : 'Edit Linker Node'}: ${escapeHtml(node.name)}</div>
      <div class="field-group">
        <label class="field-label">Name</label>
        <input type="text" id="fpEd_name_${nodeId}" class="input-sm input-full" value="${escapeAttr(node.name)}">
      </div>
      <div class="field-group">
        <label class="field-label">Description</label>
        <input type="text" id="fpEd_desc_${nodeId}" class="input-sm input-full" value="${escapeAttr(node.description || '')}">
      </div>
      <div class="field-group">
        <label class="field-label">Steps
          <span class="field-hint">— JSON array [{action, target, value, expected_after}]</span>
        </label>
        <textarea id="fpEd_steps_${nodeId}" class="textarea-main mono" rows="10">${escapeHtml(stepsJson)}</textarea>
      </div>
      ${isPage ? `
      <div class="field-group">
        <label class="field-label">Test Data <span class="field-hint">— JSON object</span></label>
        <textarea id="fpEd_td_${nodeId}" class="textarea-main mono" rows="3">${escapeHtml(tdJson)}</textarea>
      </div>
      <div class="fp-edit-divider">
        <span class="fp-edit-section-title">Custom Scenarios <span class="fp-edit-optional">optional — yours run first, AI fills the rest up to 7 total</span></span>
      </div>
      <div class="field-group">
        <label class="field-label">Your Scenarios
          <span class="field-hint">— one per line, plain description (or paste a JSON array)</span>
        </label>
        <textarea id="fpEd_custScen_${nodeId}" class="textarea-main" rows="5"
          placeholder="e.g. Create new user with valid data and verify record appears&#10;Search user by email and confirm all columns match&#10;Edit salary field and verify update is saved&#10;Delete user and confirm row is removed">${escapeHtml(custScenText)}</textarea>
      </div>
      <div class="field-group">
        <label class="field-label">Custom Test Data
          <span class="field-hint">— optional JSON for your scenarios (merged with credentials)</span>
        </label>
        <textarea id="fpEd_custTd_${nodeId}" class="textarea-main mono" rows="4"
          placeholder='{"firstName": "Soumya", "lastName": "Sahoo", "email": "soumya@test.com"}'>${escapeHtml(custTdJson)}</textarea>
      </div>` : `
      <div class="field-group">
        <label class="field-label">URL Signal <span class="field-hint">— URL fragment after navigation (e.g. /buttons)</span></label>
        <input type="text" id="fpEd_urlsig_${nodeId}" class="input-sm input-full" value="${escapeAttr(node.url_signal || '')}">
      </div>`}
      <div class="fp-edit-actions">
        <button class="btn-secondary btn-sm" onclick="_cancelFlowNodeEdit('${nodeId}')">Cancel</button>
        <button class="btn-primary btn-sm" onclick="_saveFlowNodeEdit('${nodeId}')">✓ Save Changes</button>
      </div>
    </div>`;
}

function _cancelFlowNodeEdit(nodeId) {
  // Simply re-render the full tree — cleanest approach
  if (currentFlowPlan) _renderFlowPlanTree(currentFlowPlan);
}

async function _saveFlowNodeEdit(nodeId) {
  if (!currentFlowPlan || !currentFlowId) return;
  const idx  = currentFlowPlan.nodes.findIndex(n => n.id === nodeId);
  if (idx < 0) return;
  const node = currentFlowPlan.nodes[idx];

  const name  = (document.getElementById(`fpEd_name_${nodeId}`)?.value  || '').trim();
  const desc  = (document.getElementById(`fpEd_desc_${nodeId}`)?.value  || '').trim();
  const rawSteps = document.getElementById(`fpEd_steps_${nodeId}`)?.value || '[]';

  let steps;
  try { steps = JSON.parse(rawSteps); }
  catch { toast('Invalid JSON in Steps — fix syntax and try again', 'error'); return; }

  const updates = { name, description: desc, steps };

  if (node.type === 'page') {
    const rawTd = document.getElementById(`fpEd_td_${nodeId}`)?.value || '{}';
    try { updates.test_data = JSON.parse(rawTd); }
    catch { toast('Invalid JSON in Test Data', 'error'); return; }

    // Custom scenarios — accept JSON array OR plain text (one per line)
    const rawCustScen = (document.getElementById(`fpEd_custScen_${nodeId}`)?.value || '').trim();
    if (rawCustScen) {
      try {
        const parsed = JSON.parse(rawCustScen);
        updates.custom_scenarios = Array.isArray(parsed) ? parsed : [parsed];
      } catch {
        // Plain text: split by newline, strip leading numbering, remove blanks
        updates.custom_scenarios = rawCustScen
          .split('\n')
          .map(l => l.replace(/^\s*\d+[\.\)]\s*/, '').trim())
          .filter(l => l.length > 0);
      }
    } else {
      updates.custom_scenarios = [];
    }

    const rawCustTd = (document.getElementById(`fpEd_custTd_${nodeId}`)?.value || '').trim();
    if (rawCustTd && rawCustTd !== '{}') {
      try { updates.custom_test_data = JSON.parse(rawCustTd); }
      catch { toast('Invalid JSON in Custom Test Data — check syntax', 'error'); return; }
    } else {
      updates.custom_test_data = {};
    }
  } else {
    updates.url_signal = (document.getElementById(`fpEd_urlsig_${nodeId}`)?.value || '').trim();
  }

  const saveBtn = document.querySelector(`[onclick="_saveFlowNodeEdit('${nodeId}')"]`);
  if (saveBtn) { saveBtn.textContent = 'Saving…'; saveBtn.disabled = true; }

  try {
    const r = await fetch(`${API}/api/flow/${currentFlowId}/node/${nodeId}`, {
      method:  'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify(updates),
    });
    const data = await r.json();
    if (data.error) { toast(data.error, 'error'); return; }

    // Update local state and re-render tree
    currentFlowPlan.nodes[idx] = { ...node, ...updates };
    _renderFlowPlanTree(currentFlowPlan);
    toast(`"${name}" saved successfully`, 'success');
  } catch (e) {
    toast('Save failed: ' + e.message, 'error');
    if (saveBtn) { saveBtn.textContent = '✓ Save Changes'; saveBtn.disabled = false; }
  }
}

async function _runFlowPlan(forceE2E = false) {
  if (!currentFlowId) { toast('No flow plan loaded', 'error'); return; }

  const credentials = currentConfig?.credentials || {};
  const customId    = (document.getElementById('sessionIdInput')?.value || '').trim();
  const e2eOnly     = forceE2E || document.getElementById('fpOptE2E')?.checked || false;
  const recordVideo = document.getElementById('fpOptVideo')?.checked || false;

  const runBtn = e2eOnly
    ? document.querySelector('.btn-run-e2e')
    : document.querySelector('.btn-run-flow');
  if (runBtn) { runBtn.innerHTML = 'Starting…'; runBtn.disabled = true; }

  try {
    const body = { credentials, e2e_only: e2eOnly, record_video: recordVideo };
    if (customId) body.session_id = customId;

    const r = await fetch(`${API}/api/flow/${currentFlowId}/run`, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify(body),
    });
    const data = await r.json();
    if (data.error) { toast(data.error, 'error'); return; }

    currentSession = data.session_id;
    toast(`Flow pipeline started! Session: ${data.session_id}`, 'success');
    document.getElementById('monitorSessionId').value = data.session_id;
    showView('monitor');
    connectMonitor();
  } catch (e) {
    toast('Failed to start flow: ' + e.message, 'error');
    if (runBtn) {
      runBtn.innerHTML = runBtn.classList.contains('btn-run-e2e') ? '⚡ E2E Golden Path' : '▶ Run Full Suite';
      runBtn.disabled = false;
    }
  }
}

async function _addFlowNode(type, afterId) {
  if (!currentFlowId) { toast('No flow plan loaded', 'error'); return; }
  try {
    const body = { type };
    if (afterId) body.after_id = afterId;
    const r = await fetch(`${API}/api/flow/${currentFlowId}/add_node`, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify(body),
    });
    const data = await r.json();
    if (data.error) { toast(data.error, 'error'); return; }
    const plan = data.flow_plan || data;
    currentFlowPlan = plan;
    _renderFlowPlanTree(plan);
    // Auto-open edit for the new node so user fills it in immediately
    if (data.new_node_id) _editFlowNode(data.new_node_id);
    toast(`New ${type} added — fill in the details below`, 'success');
  } catch (e) {
    toast('Failed to add node: ' + e.message, 'error');
  }
}

async function _removeFlowNode(nodeId) {
  if (!currentFlowId || !currentFlowPlan) { toast('No flow plan loaded', 'error'); return; }
  const node = currentFlowPlan.nodes.find(n => n.id === nodeId);
  if (!node) return;
  const label = `${node.type === 'page' ? 'Page' : 'Linker'} "${node.name}"`;
  if (!confirm(`Remove ${label}? This cannot be undone.`)) return;
  try {
    const r = await fetch(`${API}/api/flow/${currentFlowId}/node/${nodeId}`, {
      method: 'DELETE',
    });
    const data = await r.json();
    if (data.error) { toast(data.error, 'error'); return; }
    const plan = data.flow_plan || data;
    currentFlowPlan = plan;
    _renderFlowPlanTree(plan);
    toast(`${label} removed`, 'success');
  } catch (e) {
    toast('Failed to remove node: ' + e.message, 'error');
  }
}

async function _parseHybridMode() {
  // Step 1: Build traditional config
  if (activeTabMode === 'json') {
    await _parseJsonMode();
  } else if (currentInputType === 'form') {
    _parseStructuredForm();
  } else {
    await _parseAIText();
  }
  if (!currentConfig) return;

  // Step 2: Enrich agent goal via LLM (if goal provided)
  const goal     = (document.getElementById('agentGoal')?.value     || '').trim();
  const dataRaw  = (document.getElementById('agentTestData')?.value || '').trim();
  const agentUser = (document.getElementById('agentUsername')?.value || '').trim();
  const agentPass = (document.getElementById('agentPassword')?.value || '').trim();

  currentConfig.execution_mode = 'hybrid';

  if (!goal) return;   // no agent goal — run hybrid with traditional config only

  let testData = {};
  if (dataRaw) { try { testData = JSON.parse(dataRaw); } catch {} }
  const agentCreds = (agentUser || agentPass)
    ? { username: agentUser, password: agentPass }
    : (currentConfig.credentials || {});

  try {
    const r = await fetch(`${API}/api/parse/agent`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url: currentConfig.start_url,
        goal,
        credentials: agentCreds,
        test_data: testData,
      }),
    });
    const data = await r.json();
    if (!data.error && data.config) {
      currentConfig.goal       = data.enriched_goal || goal;
      currentConfig.test_data  = Object.keys(testData).length ? testData : currentConfig.test_data;
      currentConfig._agentPlan = data;   // store for preview append
    } else {
      currentConfig.goal = goal;
    }
  } catch {
    currentConfig.goal = goal;
  }

  // Append agent plan info to the existing config preview card
  const card = document.getElementById('configCard');
  if (card && card.style.display !== 'none') {
    _appendHybridAgentPreview(currentConfig);
    const editBtn = document.getElementById('editConfigBtn');
    if (editBtn) { editBtn.style.display = ''; editBtn.textContent = '✎ Edit'; }
  }
}

function _appendHybridAgentPreview(config) {
  const el   = document.getElementById('configPreview');
  if (!el || !config.goal) return;
  const plan = config._agentPlan || {};
  const steps = (plan.suggested_steps || []).slice(0, 5);
  el.insertAdjacentHTML('beforeend', `
    <div class="hybrid-agent-section">
      <div class="hybrid-divider">⚡ Hybrid — Agent Fallback Plan</div>
      <div class="agent-goal-preview" style="margin-top:0.5rem">
        <div class="agent-goal-label">Agent Goal</div>
        <div class="agent-goal-text">${escapeHtml(config.goal)}</div>
      </div>
      ${steps.length ? `
      <ol class="steps-list" style="margin-top:0.5rem">
        ${steps.map(s => `<li>${escapeHtml(s)}</li>`).join('')}
        ${(plan.suggested_steps || []).length > 5 ? `<li style="color:var(--text-dim)">+${(plan.suggested_steps.length - 5)} more steps…</li>` : ''}
      </ol>` : ''}
    </div>`);
}

// Structured Form → build config directly in JS, no API call
function _parseStructuredForm() {
  const username = (document.getElementById('formUsername').value || '').trim();
  const password = (document.getElementById('formPassword').value || '').trim();
  const credentials = (username || password) ? { username, password } : {};

  // ── Run options ──────────────────────────────────────────────────────────────
  const recordVideo = document.getElementById('tradOptVideo')?.checked   || false;
  const headed      = document.getElementById('tradOptHeaded')?.checked  || false;
  const e2eOnly     = document.getElementById('tradOptE2E')?.checked     || false;
  const stealth     = document.getElementById('tradOptStealth')?.checked || false;

  const pages = [];
  let firstPageFullUrl = null;   // first full URL found in any page block

  for (let i = 0; i < formPageCount; i++) {
    const nameEl           = document.getElementById(`fp_name_${i}`);
    const urlEl            = document.getElementById(`fp_url_${i}`);
    const stepsEl          = document.getElementById(`fp_steps_${i}`);
    const dataEl           = document.getElementById(`fp_data_${i}`);
    const customScenariosEl = document.getElementById(`fp_custom_scenarios_${i}`);
    if (!nameEl) continue; // page was removed

    const name      = (nameEl.value || '').trim() || `Page${i + 1}`;
    const rawUrlVal = urlEl ? (urlEl.value || '').trim() : '';
    const stepsRaw  = stepsEl ? (stepsEl.value || '').trim() : '';
    const steps = stepsRaw
      ? stepsRaw.split('\n').map(s => s.trim()).filter(Boolean)
      : [];
    let testData = {};
    if (dataEl) {
      const dr = (dataEl.value || '').trim();
      if (dr) {
        try { testData = JSON.parse(dr); }
        catch { toast(`Invalid JSON in Test Data for "${name}"`, 'error'); return; }
      }
    }

    // Custom scenarios: one per line
    const customScenarios = customScenariosEl
      ? (customScenariosEl.value || '').split('\n').map(s => s.trim()).filter(Boolean)
      : [];

    // Accept full URLs (https://...) or path patterns (/register)
    let urlPattern = rawUrlVal;
    if (rawUrlVal.startsWith('http')) {
      try {
        const parsed = new URL(rawUrlVal);
        urlPattern = parsed.pathname;
      } catch { urlPattern = rawUrlVal; }
      if (!firstPageFullUrl) firstPageFullUrl = rawUrlVal;
    }

    if (steps.length > 0) {
      pages.push({
        name, url_pattern: urlPattern, steps, test_data: testData,
        custom_scenarios: customScenarios,
        expected_after: '', next_page: '',
      });
    }
  }

  if (pages.length === 0) {
    toast('Please add at least one step', 'error'); return;
  }

  // Determine start_url: global field takes priority, then first per-page full URL
  let globalUrl = (document.getElementById('formUrl').value || '').trim();
  let startUrl;
  if (globalUrl) {
    startUrl = globalUrl.startsWith('http') ? globalUrl : 'https://' + globalUrl;
  } else if (firstPageFullUrl) {
    startUrl = firstPageFullUrl;
  } else {
    toast('Please enter a Start URL', 'error'); return;
  }

  currentConfig = {
    session_id: '', start_url: startUrl, credentials, pages,
    headless: !headed,
    record_video: recordVideo,
    e2e_only: e2eOnly,
    stealth: stealth,
    global_timeout: 30000, mock_geolocation: null, raw_input: '',
  };
  partialConfig = null;
  renderConfig({ status: 'complete', config: currentConfig });
}

// AI Text → call LLM endpoint
async function _parseAIText() {
  const input = (document.getElementById('naturalInput').value || '').trim();
  if (!input) { toast('Please describe your automation flow', 'error'); return; }

  const btn = document.querySelector('[onclick="parseInput()"]');
  btn.innerHTML = '<span>AI Parsing...</span><span>✦</span>';
  btn.disabled = true;

  try {
    let data;
    // Try LLM endpoint first, fall back to regex parser
    try {
      const r = await fetch(`${API}/api/parse/llm`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ input })
      });
      data = await r.json();
    } catch {
      const r = await fetch(`${API}/api/parse`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ input })
      });
      data = await r.json();
    }
    btn.innerHTML = '<span>Analyze Input</span><span>→</span>';
    btn.disabled = false;

    // Apply run options from the panel to the parsed config
    if (data.status === 'complete' && data.config) {
      _applyRunOptionsToConfig(data.config);
    }

    renderConfig(data);
  } catch (e) {
    btn.innerHTML = '<span>Analyze Input</span><span>→</span>';
    btn.disabled = false;
    toast('Failed to parse: ' + e.message, 'error');
  }
}

// ── Apply tradRunOptions panel values to any config object ────────────────────
function _applyRunOptionsToConfig(cfg) {
  if (!cfg) return;
  cfg.headless      = !(document.getElementById('tradOptHeaded')?.checked  || false);
  cfg.record_video  =   document.getElementById('tradOptVideo')?.checked   || false;
  cfg.e2e_only      =   document.getElementById('tradOptE2E')?.checked     || false;
  cfg.stealth       =   document.getElementById('tradOptStealth')?.checked || false;
}

// JSON mode → validate via backend
async function _parseJsonMode() {
  const input = (document.getElementById('jsonInput').value || '').trim();
  if (!input) { toast('Please enter JSON configuration', 'error'); return; }

  const btn = document.querySelector('[onclick="parseInput()"]');
  btn.innerHTML = '<span>Validating...</span><span>→</span>';
  btn.disabled = true;

  try {
    const r = await fetch(`${API}/api/parse`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ input })
    });
    const data = await r.json();
    btn.innerHTML = '<span>Analyze Input</span><span>→</span>';
    btn.disabled = false;
    renderConfig(data);
  } catch (e) {
    btn.innerHTML = '<span>Analyze Input</span><span>→</span>';
    btn.disabled = false;
    toast('Failed to parse: ' + e.message, 'error');
  }
}

// ── Render Config ──────────────────────────────────────────────────────────────

function renderConfig(data) {
  const card       = document.getElementById('configCard');
  const statusBadge = document.getElementById('configStatus');
  const editBtn    = document.getElementById('editConfigBtn');
  card.style.display = '';

  if (data.status === 'complete') {
    currentConfig = data.config;
    partialConfig = null;
    statusBadge.textContent = '✓ Complete';
    statusBadge.className   = 'badge-success';

    // Reset edit section
    document.getElementById('configEditSection').style.display = 'none';
    document.getElementById('configPreview').style.display = '';
    if (editBtn) { editBtn.style.display = ''; editBtn.textContent = '✎ Edit'; }

    renderConfigPreview(data.config);
    document.getElementById('missingFieldsSection').style.display = 'none';
    document.getElementById('configActions').style.display = '';
    toast('Configuration validated!', 'success');

  } else {
    partialConfig = data.partial_config;
    currentConfig = null;
    statusBadge.textContent = '⚠ Incomplete';
    statusBadge.className   = 'badge-warning';

    document.getElementById('configPreview').style.display = '';
    document.getElementById('configEditSection').style.display = 'none';
    if (editBtn) editBtn.style.display = 'none';

    renderPartialPreview(data.partial_config);
    renderMissingFields(data.missing_fields);
    document.getElementById('configActions').style.display = 'none';
  }
}

function renderConfigPreview(config) {
  const el = document.getElementById('configPreview');
  const pages = config.pages || [];

  const pageCardsHtml = pages.map((p, i) => {
    const steps = (p.steps || []);
    const testData = p.test_data || {};
    const testScenarios = p.test_scenarios || [];
    const hasTestData = Object.keys(testData).length > 0;
    const hasScenarios = testScenarios.length > 0;

    const stepsJson = steps.map(s => `    "${escapeHtml(s)}"`).join(',\n');
    const testDataJson = hasTestData
      ? '{\n' + Object.entries(testData).map(([k,v]) =>
          `      "${escapeHtml(k)}": "${escapeHtml(String(v))}"`).join(',\n') + '\n    }'
      : '{}';
    const scenariosJson = hasScenarios
      ? `[ ${testScenarios.map(s => `"${escapeHtml(s)}"`).join(', ')} ]`
      : '';

    return `
    <div class="page-json-card" id="page-card-${i}">
      <div class="page-json-header">
        <span class="page-json-index">${i + 1}</span>
        <span class="page-json-name">${escapeHtml(p.name)}</span>
        ${p.url_pattern ? `<span class="page-json-url">${escapeHtml(p.url_pattern)}</span>` : ''}
        <button class="page-json-toggle" onclick="togglePageJson(${i})" title="Collapse/expand">▾</button>
      </div>
      <div class="page-json-body" id="page-json-body-${i}">
        <pre class="page-json-pre">{
  "name": "${escapeHtml(p.name)}",
  "url_pattern": "${escapeHtml(p.url_pattern || '')}",
  "steps": [
${stepsJson}
  ],
  "test_data": ${testDataJson}${hasScenarios ? `,
  "test_scenarios": ${scenariosJson}` : ''}
}</pre>
      </div>
    </div>`;
  }).join('');

  el.innerHTML = `
    <div class="config-meta-row">
      <span class="config-meta-chip">🌐 ${escapeHtml(config.start_url)}</span>
      ${config.credentials && config.credentials.username
        ? `<span class="config-meta-chip">👤 ${escapeHtml(config.credentials.username)} / ${'•'.repeat(8)}</span>`
        : ''}
      <span class="config-meta-chip">${pages.length} Page${pages.length !== 1 ? 's' : ''}</span>
    </div>
    <div class="pages-json-list">
      ${pageCardsHtml}
    </div>`;
}

function togglePageJson(idx) {
  const body = document.getElementById(`page-json-body-${idx}`);
  const btn  = document.querySelector(`#page-card-${idx} .page-json-toggle`);
  if (!body) return;
  const collapsed = body.style.display === 'none';
  body.style.display = collapsed ? '' : 'none';
  if (btn) btn.textContent = collapsed ? '▾' : '▸';
}

function renderPartialPreview(partial) {
  const el = document.getElementById('configPreview');
  el.innerHTML = `
    <div class="config-meta-row">
      <span class="config-meta-chip" style="color:var(--warning)">
        ⚠ ${partial && partial.start_url ? escapeHtml(partial.start_url) : 'No URL detected'}
      </span>
    </div>
    <div style="color:var(--text-dim);font-size:0.8rem;margin-top:0.5rem">
      Fill in the missing fields below to complete the configuration.
    </div>`;
}

function renderMissingFields(fields) {
  const section = document.getElementById('missingFieldsSection');
  const list    = document.getElementById('missingList');
  const form    = document.getElementById('missingForm');

  section.style.display = '';
  list.innerHTML = '<ul style="margin:0.5rem 0 0 1rem">' +
    (fields || []).map(f => `<li style="font-size:0.8rem;margin-bottom:0.2rem">${escapeHtml(f)}</li>`).join('') + '</ul>';

  form.innerHTML = (fields || []).map(f => {
    const key = f.split(' ')[0];
    if (key === 'start_url') return `
      <div class="field-group">
        <label class="field-label">Start URL</label>
        <input type="text" id="fill_start_url" class="input-sm input-full" placeholder="https://app.example.com">
      </div>`;
    if (key === 'pages') return `
      <div class="field-group">
        <label class="field-label">Pages &amp; Steps (JSON)</label>
        <textarea id="fill_pages" class="textarea-main mono" rows="6"
          placeholder='[{"name":"Page1","steps":["enter username","click Submit"]}]'></textarea>
      </div>`;
    return '';
  }).join('');
}

async function fillMissing() {
  const fills  = {};
  const urlEl  = document.getElementById('fill_start_url');
  const pagesEl = document.getElementById('fill_pages');

  if (urlEl)   fills.start_url = urlEl.value.trim();
  if (pagesEl) {
    try { fills.pages = JSON.parse(pagesEl.value); }
    catch { toast('Invalid JSON for pages', 'error'); return; }
  }

  try {
    const r = await fetch(`${API}/api/parse/fill`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ partial_config: partialConfig, fills })
    });
    const data = await r.json();
    renderConfig(data);
  } catch (e) {
    toast('Error: ' + e.message, 'error');
  }
}

// ── Config Edit Panel ──────────────────────────────────────────────────────────

function toggleConfigEdit() {
  const editSection = document.getElementById('configEditSection');
  const previewEl   = document.getElementById('configPreview');
  const editBtn     = document.getElementById('editConfigBtn');

  const isEditing = editSection.style.display !== 'none';

  if (isEditing) {
    // Cancel: hide edit, show preview
    editSection.style.display = 'none';
    previewEl.style.display   = '';
    if (editBtn) editBtn.textContent = '✎ Edit';
  } else {
    // Open: hide preview, show edit form
    if (currentConfig) renderConfigEdit(currentConfig);
    editSection.style.display = '';
    previewEl.style.display   = 'none';
    if (editBtn) editBtn.textContent = '✕ Cancel';
  }
}

function renderConfigEdit(config) {
  // Agent mode: use dedicated agent edit form
  if (executionMode === 'agentic' || (config.goal && !(config.pages || []).length)) {
    _renderAgentConfigEdit(config);
    return;
  }
  const el    = document.getElementById('configEditSection');
  const pages = config.pages || [];
  _editPageCount = pages.length;

  el.innerHTML = `
    <div class="edit-config-form">
      <div class="edit-section-hdr">Edit Configuration</div>

      <div class="field-group">
        <label class="field-label">Start URL <span class="required-star">*</span></label>
        <input type="url" id="edit_url" class="input-sm input-full"
               value="${escapeAttr(config.start_url || '')}">
      </div>

      <div class="cred-row">
        <div class="field-group">
          <label class="field-label">Username <span class="field-hint">optional</span></label>
          <input type="text" id="edit_user" class="input-sm input-full"
                 value="${escapeAttr((config.credentials || {}).username || '')}">
        </div>
        <div class="field-group">
          <label class="field-label">Password <span class="field-hint">optional</span></label>
          <input type="password" id="edit_pass" class="input-sm input-full"
                 value="${escapeAttr((config.credentials || {}).password || '')}">
        </div>
      </div>

      <div class="edit-section-hdr" style="margin-top:1.25rem">Pages</div>
      <div id="editPagesContainer">
        ${pages.map((p, i) => _renderEditPageBlock(p, i)).join('')}
      </div>
      <button class="btn-add-page" onclick="addEditPage()">+ Add Page</button>

      <div class="edit-form-actions">
        <button class="btn-secondary" onclick="toggleConfigEdit()">Cancel</button>
        <button class="btn-primary" onclick="saveConfigEdit()" style="min-width:150px">✓ Apply Changes</button>
      </div>
    </div>`;
}

function _renderEditPageBlock(page, idx) {
  const steps       = (page.steps || []).join('\n');
  const testDataRaw = page.test_data && Object.keys(page.test_data || {}).length > 0
    ? JSON.stringify(page.test_data, null, 2) : '';
  const customScRaw = (page.custom_scenarios || [])
    .map(s => (typeof s === 'string' ? s : (s.name || '') + (s.description ? ' — ' + s.description : '')))
    .join('\n');

  return `
    <div class="page-block" id="ep_${idx}">
      <div class="page-block-header">
        <span class="page-block-title">Page ${idx + 1}</span>
        <button class="btn-remove-page" onclick="removeEditPage(${idx})">✕ Remove</button>
      </div>
      <div class="cred-row">
        <div class="field-group">
          <label class="field-label">Page Name</label>
          <input type="text" id="ep_name_${idx}" class="input-sm input-full"
                 value="${escapeAttr(page.name || '')}">
        </div>
        <div class="field-group">
          <label class="field-label">URL Pattern <span class="field-hint">optional</span></label>
          <input type="text" id="ep_url_${idx}" class="input-sm input-full"
                 value="${escapeAttr(page.url_pattern || '')}">
        </div>
      </div>
      <div class="field-group">
        <label class="field-label">Steps <span class="field-hint">— one per line</span></label>
        <textarea id="ep_steps_${idx}" class="textarea-main" rows="4">${escapeHtml(steps)}</textarea>
      </div>
      <div class="field-group">
        <label class="field-label">Test Data <span class="field-hint">— JSON object passed as happy_path seed data</span></label>
        <textarea id="ep_data_${idx}" class="textarea-main mono" rows="2">${escapeHtml(testDataRaw)}</textarea>
      </div>
      <div class="field-group">
        <label class="field-label">Custom Scenarios <span class="field-hint">— one per line, e.g. "test_wrong_creds — wrong username/password"</span></label>
        <textarea id="ep_custom_${idx}" class="textarea-main mono" rows="2"
          placeholder="test_wrong_creds — login with incorrect credentials&#10;test_empty_fields — submit with all fields blank">${escapeHtml(customScRaw)}</textarea>
      </div>
    </div>`;
}

function _renderAgentConfigEdit(config) {
  const el    = document.getElementById('configEditSection');
  const tdRaw = config.test_data && Object.keys(config.test_data).length
    ? JSON.stringify(config.test_data, null, 2) : '';
  const plan  = config._agentPlan || {};
  const stepsHint = (plan.suggested_steps || []).length
    ? `<div class="steps-hint">AI suggested: ${plan.suggested_steps.slice(0, 3).map(escapeHtml).join(' · ')}${plan.suggested_steps.length > 3 ? ' …' : ''}</div>`
    : '';

  el.innerHTML = `
    <div class="edit-config-form">
      <div class="edit-section-hdr">Edit Agent Configuration</div>
      <div class="field-group">
        <label class="field-label">Start URL <span class="required-star">*</span></label>
        <input type="url" id="edit_agent_url" class="input-sm input-full"
               value="${escapeAttr(config.start_url || '')}">
      </div>
      <div class="cred-row">
        <div class="field-group">
          <label class="field-label">Username <span class="field-hint">optional</span></label>
          <input type="text" id="edit_agent_user" class="input-sm input-full"
                 value="${escapeAttr((config.credentials || {}).username || '')}">
        </div>
        <div class="field-group">
          <label class="field-label">Password <span class="field-hint">optional</span></label>
          <input type="password" id="edit_agent_pass" class="input-sm input-full"
                 value="${escapeAttr((config.credentials || {}).password || '')}">
        </div>
      </div>
      <div class="field-group">
        <label class="field-label">
          Agent Goal <span class="required-star">*</span>
          <span class="field-hint">— the AI will re-plan if you change this</span>
        </label>
        ${stepsHint}
        <textarea id="edit_agent_goal" class="textarea-main" rows="5">${escapeHtml(config.goal || '')}</textarea>
      </div>
      <div class="field-group">
        <label class="field-label">Test Data <span class="field-hint">— JSON key-value pairs</span></label>
        <textarea id="edit_agent_data" class="textarea-main mono" rows="3">${escapeHtml(tdRaw)}</textarea>
      </div>
      <div class="edit-form-actions">
        <button class="btn-secondary" onclick="toggleConfigEdit()">Cancel</button>
        <button class="btn-primary" onclick="saveAgentConfigEdit()" style="min-width:160px">✓ Apply &amp; Preview</button>
      </div>
    </div>`;
}

async function saveAgentConfigEdit() {
  const url      = (document.getElementById('edit_agent_url')?.value  || '').trim();
  const goal     = (document.getElementById('edit_agent_goal')?.value || '').trim();
  const user     = (document.getElementById('edit_agent_user')?.value || '').trim();
  const pass     = (document.getElementById('edit_agent_pass')?.value || '').trim();
  const dataRaw  = (document.getElementById('edit_agent_data')?.value || '').trim();

  if (!url)  { toast('Start URL is required', 'error');  return; }
  if (!goal) { toast('Agent Goal is required', 'error'); return; }

  let testData = {};
  if (dataRaw) {
    try { testData = JSON.parse(dataRaw); }
    catch { toast('Invalid JSON in Test Data', 'error'); return; }
  }

  const saveBtn = document.querySelector('[onclick="saveAgentConfigEdit()"]');
  if (saveBtn) { saveBtn.innerHTML = 'Re-processing…'; saveBtn.disabled = true; }

  // Re-enrich with LLM if goal changed
  const goalChanged = currentConfig && currentConfig.goal !== goal;
  if (goalChanged) {
    try {
      const r = await fetch(`${API}/api/parse/agent`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: url.startsWith('http') ? url : 'https://' + url,
          goal,
          credentials: (user || pass) ? { username: user, password: pass } : {},
          test_data: testData,
        }),
      });
      const data = await r.json();
      if (!data.error && data.config) {
        currentConfig = {
          ...data.config,
          credentials: (user || pass) ? { username: user, password: pass } : (data.config.credentials || {}),
          test_data: testData,
          execution_mode: executionMode,
        };
        document.getElementById('configEditSection').style.display = 'none';
        document.getElementById('configPreview').style.display     = '';
        const editBtn = document.getElementById('editConfigBtn');
        if (editBtn) editBtn.textContent = '✎ Edit Goal';
        _renderAgentEnrichedPreview(data);
        if (saveBtn) { saveBtn.innerHTML = '✓ Apply & Preview'; saveBtn.disabled = false; }
        toast('✦ AI re-planned your goal!', 'success');
        return;
      }
    } catch {}
  }

  // Fallback: just update config values
  currentConfig = {
    ...(currentConfig || {}),
    start_url:      url.startsWith('http') ? url : 'https://' + url,
    credentials:    (user || pass) ? { username: user, password: pass } : {},
    goal,
    test_data:      testData,
    execution_mode: executionMode,
  };

  document.getElementById('configEditSection').style.display = 'none';
  document.getElementById('configPreview').style.display     = '';
  const editBtn = document.getElementById('editConfigBtn');
  if (editBtn) editBtn.textContent = '✎ Edit Goal';
  _renderAgentConfigPreview(currentConfig);
  if (saveBtn) { saveBtn.innerHTML = '✓ Apply & Preview'; saveBtn.disabled = false; }
  toast('Configuration updated!', 'success');
}

function addEditPage() {
  const container = document.getElementById('editPagesContainer');
  if (!container) return;
  const idx = _editPageCount++;
  const div = document.createElement('div');
  div.innerHTML = _renderEditPageBlock(
    { name: `Page${idx + 1}`, steps: [], url_pattern: '', test_data: {} }, idx
  );
  container.appendChild(div.firstElementChild);
}

function removeEditPage(idx) {
  const el = document.getElementById(`ep_${idx}`);
  if (el) el.remove();
}

function saveConfigEdit() {
  const url = (document.getElementById('edit_url').value || '').trim();
  if (!url) { toast('Start URL is required', 'error'); return; }

  const username = (document.getElementById('edit_user').value || '').trim();
  const password = (document.getElementById('edit_pass').value || '').trim();

  const pages = [];
  document.querySelectorAll('#editPagesContainer .page-block').forEach(el => {
    const rawId   = el.id.replace('ep_', '');
    const nameEl  = document.getElementById(`ep_name_${rawId}`);
    const urlEl   = document.getElementById(`ep_url_${rawId}`);
    const stepsEl = document.getElementById(`ep_steps_${rawId}`);
    const dataEl  = document.getElementById(`ep_data_${rawId}`);
    if (!nameEl) return;

    const name    = (nameEl.value || '').trim() || `Page${pages.length + 1}`;
    const urlPat  = urlEl   ? (urlEl.value   || '').trim() : '';
    const stepsRaw = stepsEl ? (stepsEl.value || '').trim() : '';
    const steps   = stepsRaw.split('\n').map(s => s.trim()).filter(Boolean);
    let testData  = {};
    if (dataEl) {
      const dr = (dataEl.value || '').trim();
      if (dr) {
        try { testData = JSON.parse(dr); }
        catch { toast(`Invalid JSON in Test Data for "${name}"`, 'error'); return; }
      }
    }
    // Read custom_scenarios — textarea with one scenario per line
    const customEl = document.getElementById(`ep_custom_${rawId}`);
    const customScenarios = customEl
      ? (customEl.value || '').split('\n').map(s => s.trim()).filter(Boolean)
      : [];
    if (steps.length > 0) {
      pages.push({ name, url_pattern: urlPat, steps, test_data: testData,
                   custom_scenarios: customScenarios, expected_after: '', next_page: '' });
    }
  });

  if (pages.length === 0) { toast('Add at least one page with steps', 'error'); return; }

  currentConfig = {
    ...(currentConfig || {}),
    start_url:   url.startsWith('http') ? url : 'https://' + url,
    credentials: (username || password) ? { username, password } : {},
    pages,
  };

  // Exit edit mode and re-render preview
  document.getElementById('configEditSection').style.display = 'none';
  document.getElementById('configPreview').style.display     = '';
  const editBtn = document.getElementById('editConfigBtn');
  if (editBtn) editBtn.textContent = '✎ Edit';

  renderConfigPreview(currentConfig);
  toast('Configuration updated!', 'success');
}

// ── Start Pipeline ─────────────────────────────────────────────────────────────

async function startPipeline() {
  // Flow plan mode: delegate to the dedicated flow runner
  if (currentConfig && currentConfig._isFlowPlan) { _runFlowPlan(); return; }

  if (!currentConfig) { toast('No valid configuration', 'error'); return; }
  if (!executionMode) { toast('Please select an execution mode', 'error'); return; }

  // Always stamp the current execution_mode + run options before sending
  currentConfig.execution_mode = executionMode;
  if (executionMode !== 'agentic') {
    _applyRunOptionsToConfig(currentConfig);
  }

  const customId = document.getElementById('sessionIdInput').value.trim();
  if (customId) currentConfig.session_id = customId;

  try {
    const r = await fetch(`${API}/api/run`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ config: currentConfig })
    });
    const data = await r.json();
    if (data.error) { toast(data.error, 'error'); return; }

    currentSession = data.session_id;
    toast(`Pipeline started! Session: ${data.session_id}`, 'success');

    document.getElementById('monitorSessionId').value = data.session_id;
    showView('monitor');
    connectMonitor();
  } catch (e) {
    toast('Failed to start pipeline: ' + e.message, 'error');
  }
}

// ── Sessions List ──────────────────────────────────────────────────────────────

async function loadSessions() {
  try {
    const r = await fetch(`${API}/api/sessions`);
    const sessions = await r.json();
    const activeView = document.querySelector('.view.active').id;

    if (activeView === 'view-sessions') {
      renderSessionsList(sessions);
    } else if (activeView === 'view-reports') {
      renderReportsList(sessions);
    } else {
      renderSessionsList(sessions);
      renderReportsList(sessions);
    }
  } catch (e) {
    toast('Failed to load sessions: ' + e.message, 'error');
  }
}

function renderSessionsList(sessions) {
  const el = document.getElementById('sessionsList');
  if (!sessions.length) {
    el.innerHTML = '<div class="empty-state"><div class="empty-icon">◈</div><div class="empty-text">No sessions yet. Start your first pipeline.</div></div>';
    return;
  }
  el.innerHTML = sessions.map(s => `
    <div class="session-card" onclick="openSession('${s.session_id}')">
      <div class="session-id-display">${escapeHtml(s.session_id)}</div>
      <div class="session-url">${escapeHtml(s.start_url)}</div>
      <div class="session-meta">
        <span class="status-pill status-${s.status}">${s.status}</span>
        <span>${s.created_at ? s.created_at.substring(0, 16) : ''}</span>
      </div>
    </div>`).join('');
}

function renderReportsList(sessions) {
  const el = document.getElementById('reportsList');
  if (!sessions.length) {
    el.innerHTML = '<div class="empty-state"><div class="empty-icon">▣</div><div class="empty-text">No reports available yet.</div></div>';
    return;
  }
  el.innerHTML = sessions.map(s => `
    <div class="session-card" onclick="openReport('${s.session_id}')">
      <div class="session-id-display">📊 ${escapeHtml(s.session_id)}</div>
      <div class="session-url">${escapeHtml(s.start_url)}</div>
      <div class="session-meta">
        <span class="status-pill status-${s.status}">${s.status}</span>
        <div style="display:flex;gap:0.5rem">
          <button class="btn-xs" onclick="event.stopPropagation();openReport('${s.session_id}')">View Report</button>
          <button class="btn-xs" onclick="event.stopPropagation();exportZip('${s.session_id}')">Export ZIP</button>
        </div>
      </div>
    </div>`).join('');
}

function openSession(sessionId) {
  document.getElementById('monitorSessionId').value = sessionId;
  showView('monitor');
  connectMonitor();
}

function openReport(sessionId) {
  window.open(`${API}/api/report/${sessionId}`, '_blank');
}

async function exportZip(sessionId) {
  window.location.href = `${API}/api/export/${sessionId}`;
  toast('Downloading ZIP...', 'info');
}

// ── Sessions tab switcher ──────────────────────────────────────────────────────

function showSessionsTab(tab) {
  document.querySelectorAll('.stab').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.stab-panel').forEach(p => p.classList.remove('active'));
  document.getElementById(`stab-${tab}`)?.classList.add('active');
  const panelMap = { history: 'sessionsList', flows: 'savedFlowsList', templates: 'templatesList' };
  document.getElementById(panelMap[tab] || 'sessionsList')?.classList.add('active');
  if (tab === 'templates') loadTemplates();
}

// ── Templates ──────────────────────────────────────────────────────────────────

async function loadTemplates() {
  const el = document.getElementById('templatesList');
  if (!el) return;
  try {
    const r = await fetch(`${API}/api/templates`);
    const data = await r.json();
    renderTemplatesList(data.templates || []);
  } catch (e) {
    el.innerHTML = `<div class="empty-state"><div class="empty-text">Could not load templates: ${escapeHtml(e.message)}</div></div>`;
  }
}

function renderTemplatesList(templates) {
  const el = document.getElementById('templatesList');
  if (!el) return;
  if (!templates.length) {
    el.innerHTML = '<div class="empty-state"><div class="empty-icon">☆</div><div class="empty-text">No saved templates yet. Configure a run and click "Save as Template".</div></div>';
    return;
  }
  el.innerHTML = templates.map(t => `
    <div class="session-card">
      <div class="session-id-display">☆ ${escapeHtml(t.name)}</div>
      <div class="session-url">${escapeHtml(t.start_url || '')} — ${t.page_count || 0} page(s)</div>
      ${t.description ? `<div class="session-url" style="color:var(--text-dim)">${escapeHtml(t.description)}</div>` : ''}
      <div class="session-meta">
        <span>${t.updated_at ? t.updated_at.substring(0, 16) : ''}</span>
        <div style="display:flex;gap:0.5rem">
          <button class="btn-xs" onclick="runTemplate('${t.template_id}')">▶ Run</button>
          <button class="btn-xs" onclick="deleteTemplate('${t.template_id}')">✕ Delete</button>
        </div>
      </div>
    </div>`).join('');
}

async function saveCurrentAsTemplate() {
  if (!currentConfig) { toast('Build a config first before saving as template', 'error'); return; }
  const name = prompt('Template name:', 'My Config Template');
  if (!name || !name.trim()) return;
  const description = prompt('Description (optional):', '') || '';
  try {
    const r = await fetch(`${API}/api/templates`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim(), description, config: currentConfig }),
    });
    const data = await r.json();
    if (data.error) { toast(data.error, 'error'); return; }
    toast(`Template saved: ${name}`, 'success');
  } catch (e) {
    toast('Failed to save template: ' + e.message, 'error');
  }
}

async function runTemplate(templateId) {
  const customId = prompt('Session ID (leave blank = auto-generate):', '') || '';
  try {
    const body = {};
    if (customId.trim()) body.session_id = customId.trim();
    const r = await fetch(`${API}/api/templates/${templateId}/run`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await r.json();
    if (data.error) { toast(data.error, 'error'); return; }
    currentSession = data.session_id;
    toast(`Pipeline started from template! Session: ${data.session_id}`, 'success');
    document.getElementById('monitorSessionId').value = data.session_id;
    showView('monitor');
    connectMonitor();
  } catch (e) {
    toast('Failed to run template: ' + e.message, 'error');
  }
}

async function deleteTemplate(templateId) {
  if (!confirm('Delete this template?')) return;
  try {
    const r = await fetch(`${API}/api/templates/${templateId}`, { method: 'DELETE' });
    const data = await r.json();
    if (data.error) { toast(data.error, 'error'); return; }
    toast('Template deleted', 'success');
    loadTemplates();
  } catch (e) {
    toast('Failed to delete template: ' + e.message, 'error');
  }
}

// ── Saved Flows ────────────────────────────────────────────────────────────────

async function loadSavedFlows() {
  try {
    const r = await fetch(`${API}/api/flows`);
    const data = await r.json();
    renderSavedFlowsList(data.flows || []);
  } catch (e) {
    const el = document.getElementById('savedFlowsList');
    if (el) el.innerHTML = `<div class="empty-state"><div class="empty-text">Could not load flows: ${escapeHtml(e.message)}</div></div>`;
  }
}

function renderSavedFlowsList(flows) {
  const el = document.getElementById('savedFlowsList');
  if (!el) return;
  if (!flows.length) {
    el.innerHTML = '<div class="empty-state"><div class="empty-icon">⚡</div><div class="empty-text">No saved flows yet. Build a flow from the New Pipeline view.</div></div>';
    return;
  }
  el.innerHTML = flows.map(f => `
    <div class="sf-card">
      <div class="sf-card-header">
        <span class="sf-flow-id">${escapeHtml(f.flow_id || '')}</span>
        <span class="sf-meta">${f.node_count || 0} nodes · ${f.updated_at ? f.updated_at.substring(0, 16) : ''}</span>
      </div>
      <div class="sf-goal">${escapeHtml((f.raw_goal || '').substring(0, 120))}${(f.raw_goal || '').length > 120 ? '…' : ''}</div>
      <div class="sf-url">${escapeHtml(f.start_url || '')}</div>
      <div class="sf-actions">
        <button class="btn-xs sf-load-btn" onclick="loadFlowIntoComposer('${escapeHtml(f.flow_id)}')">
          📂 Load &amp; Edit
        </button>
        <button class="btn-xs sf-run-btn" onclick="rerunSavedFlow('${escapeHtml(f.flow_id)}', '${escapeHtml((f.raw_goal || '').substring(0, 40))}')">
          ▶ Re-run
        </button>
      </div>
    </div>`).join('');
}

async function loadFlowIntoComposer(flowId) {
  try {
    const r = await fetch(`${API}/api/flow/${encodeURIComponent(flowId)}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    const plan = data.flow_plan || data;

    currentFlowPlan   = plan;
    currentFlowId     = plan.flow_id || flowId;
    currentConfig     = { _isFlowPlan: true, flow_id: currentFlowId };

    showView('compose');
    _renderFlowPlanTree(plan);

    const ca = document.getElementById('configActions');
    if (ca) ca.style.display = 'none';
    const eb = document.getElementById('editConfigBtn');
    if (eb) eb.style.display = 'none';

    toast('Flow loaded — review and click Run Flow Pipeline to execute.', 'info');
  } catch (e) {
    toast('Failed to load flow: ' + e.message, 'error');
  }
}

async function rerunSavedFlow(flowId, label) {
  const sid = document.getElementById('sessionIdInput')?.value?.trim() || '';
  const sessionId = sid || Math.random().toString(36).substring(2, 10);

  try {
    const r = await fetch(`${API}/api/flow/${encodeURIComponent(flowId)}/run`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();

    document.getElementById('monitorSessionId').value = data.session_id;
    showView('monitor');
    connectMonitor();
    toast(`Re-running flow "${label}"…`, 'info');
  } catch (e) {
    toast('Failed to re-run flow: ' + e.message, 'error');
  }
}

// ── Monitor / SSE ──────────────────────────────────────────────────────────────

function connectMonitor() {
  const sid = document.getElementById('monitorSessionId').value.trim();
  if (!sid) { toast('Enter a session ID', 'error'); return; }

  currentSession = sid;
  feedItems = [];

  if (sseSource) { sseSource.close(); sseSource = null; }

  document.getElementById('monitorLayout').style.display = '';
  document.getElementById('monitorEmpty').style.display  = 'none';
  document.getElementById('agentFeed').innerHTML = '';
  document.getElementById('pageProgressList').innerHTML = '';
  const dlPanel = document.getElementById('downloadPanel');
  if (dlPanel) { dlPanel.style.display = 'none'; dlPanel.innerHTML = ''; }

  loadSessionSummary(sid);

  sseSource = new EventSource(`${API}/api/stream/${sid}`);
  sseSource.onmessage = (e) => {
    try { handleSSEEvent(JSON.parse(e.data)); } catch {}
  };
  sseSource.onerror = () => {
    addFeedItem('system', '⚠ SSE connection lost. Reconnecting...', 'WARN');
    setTimeout(() => { if (currentSession === sid) connectMonitor(); }, 3000);
  };

  toast(`Connected to session ${sid}`, 'info');
}

async function loadSessionSummary(sid) {
  try {
    const r = await fetch(`${API}/api/sessions/${sid}`);
    if (!r.ok) return;
    renderSessionSummary(await r.json());
  } catch {}
}

function handleSSEEvent(payload) {
  const { event, data } = payload;
  if (!data) return;

  const msg   = data.msg || data.message || JSON.stringify(data);
  const agent = data.agent || 'system';
  const level = classifyEvent(event, data);

  const details = [];
  if (data.llm_prompt_preview)   details.push({ label: '🧠 Prompt',   text: data.llm_prompt_preview,   cls: 'detail-think' });
  if (data.llm_response_preview) details.push({ label: '⚙ Response',  text: data.llm_response_preview, cls: 'detail-code'  });
  if (data.error_type)           details.push({ label: '✗ Error type', text: data.error_type,           cls: 'detail-error' });
  if (data.error_detail)         details.push({ label: '  Detail',     text: data.error_detail,         cls: 'detail-error' });
  if (data.critic_analysis)      details.push({ label: '🔧 Critic',   text: data.critic_analysis,      cls: 'detail-heal'  });
  if (data.error_summary)        details.push({ label: '  Errors',     text: data.error_summary,        cls: 'detail-error' });
  if (data.graph_description)    details.push({ label: '◈ Graph',      text: data.graph_description,    cls: 'detail-info'  });
  if (data.execution_order)      details.push({ label: '  Exec order', text: Array.isArray(data.execution_order) ? data.execution_order.join(' → ') : data.execution_order, cls: 'detail-info' });
  if (data.attempt !== undefined) details.push({ label: '  Attempt',   text: `#${data.attempt}`,       cls: 'detail-info'  });
  if (data.passed  !== undefined) details.push({ label: '  Passed',    text: String(data.passed),       cls: 'detail-success' });
  if (data.failed  !== undefined && data.failed > 0) details.push({ label: '  Failed', text: String(data.failed), cls: 'detail-error' });
  if (data.next_node)             details.push({ label: '⇢ Route',     text: data.next_node,            cls: 'detail-route' });
  if (data.pom_changed !== undefined) details.push({ label: '  POM changed', text: String(data.pom_changed), cls: 'detail-code' });
  if (data.test_output && event === 'tests_ran') {
    const lines = data.test_output.split('\n').filter(l => l.trim()).slice(0, 5).join('\n');
    if (lines) details.push({ label: '  Output', text: lines, cls: 'detail-run' });
  }

  addFeedItem(agent, msg, level, details);

  if (['page_start','page_validated','page_failed','healing_start',
       'dom_scanned','code_generated','tests_ran','patch_applied'].includes(event)) {
    loadSessionSummary(currentSession);
  }

  if (event === 'pipeline_complete') {
    addFeedItem('system', '🎉 Pipeline finished!', 'SUCCESS', []);
    loadSessionSummary(currentSession);
    loadSessions();
    if (data.summary) {
      renderDownloadPanel(currentSession, data.summary);
    } else {
      fetch(`${API}/api/sessions/${currentSession}`)
        .then(r => r.json())
        .then(summary => renderDownloadPanel(currentSession, summary))
        .catch(() => renderDownloadPanel(currentSession, null));
    }
  }
}

function classifyEvent(event, data) {
  if (['page_validated','pipeline_complete','progress'].includes(event)) return 'SUCCESS';
  if (['error','page_failed'].includes(event))                           return 'ERROR';
  if (['healing_start','patch_applied','critic_done'].includes(event))   return 'HEAL';
  if (['debug_injected','debug_phase','debug_rerun'].includes(event))    return 'HEAL';
  if (event === 'agent_start')                                           return 'AGENT';
  if (event === 'llm_thinking')                                          return 'THINK';
  if (['llm_response','code_phase','code_generated'].includes(event))    return 'CODE';
  if (['tests_ran','debug_rerun'].includes(event))                       return 'RUN';
  if (['dom_scanning','locators_scored','data_parsed'].includes(event))  return 'INFO';
  if (event === 'route')                                                 return 'ROUTE';
  if (['graph_built','tree_built'].includes(event))                      return 'INFO';
  if (['warn','no_progress','skip'].includes(event))                     return 'WARN';
  return 'INFO';
}

function addFeedItem(agent, msg, level, details) {
  details = details || [];
  const feed = document.getElementById('agentFeed');
  const item = document.createElement('div');
  item.className = `feed-item level-${level}`;

  const detailsHtml = details.map(d => `
    <div class="feed-detail ${d.cls || ''}">
      <span class="feed-detail-label">${escapeHtml(d.label)}</span>
      <span class="feed-detail-text">${escapeHtml(String(d.text).slice(0, 300))}</span>
    </div>`).join('');

  const hasDetails = details.length > 0;
  item.innerHTML = `
    <div class="feed-item-header">
      <span class="feed-agent">${escapeHtml(agent)}</span>
      <span class="feed-msg">${escapeHtml(msg)}</span>
      ${hasDetails ? `<button class="feed-expand" onclick="this.closest('.feed-item').classList.toggle('expanded')">▼</button>` : ''}
    </div>
    ${hasDetails ? `<div class="feed-details">${detailsHtml}</div>` : ''}`;

  feed.insertBefore(item, feed.firstChild);
  feedItems.push({ agent, msg, level });
  while (feed.children.length > 200) feed.removeChild(feed.lastChild);
}

function clearFeed() {
  document.getElementById('agentFeed').innerHTML = '';
  feedItems = [];
}

function renderSessionSummary(data) {
  if (!data || !data.pages) return;

  const progList = document.getElementById('pageProgressList');
  progList.innerHTML = data.pages.map(p => {
    const iconClass = { VALIDATED:'icon-validated', HEALING:'icon-healing',
      CODE_GENERATED:'icon-running', DOM_SCANNED:'icon-running',
      FAILED_MAX:'icon-failed', PENDING:'icon-pending' }[p.status] || 'icon-pending';
    const iconChar = { VALIDATED:'✓', HEALING:'↻', CODE_GENERATED:'⚙',
      DOM_SCANNED:'◉', FAILED_MAX:'⚠', PENDING:'○' }[p.status] || '○';
    return `
      <div class="page-progress-item">
        <div class="page-prog-icon ${iconClass}">${iconChar}</div>
        <div class="page-prog-info">
          <div class="page-prog-name">${escapeHtml(p.page_name)}</div>
          <div class="page-prog-sub">${p.best_passed}/${p.best_total} tests · ${p.healing_attempts} heals</div>
        </div>
        <div class="page-prog-badge">
          <span class="status-pill status-${p.status}">${p.pass_rate || 0}%</span>
        </div>
      </div>`;
  }).join('');

  const statsEl = document.getElementById('sessionStatsPanel');
  statsEl.innerHTML = `
    <div class="stat-box">
      <span class="stat-num" style="color:#818cf8">${data.pages.length}</span>
      <div class="stat-label">Pages</div>
    </div>
    <div class="stat-box">
      <span class="stat-num" style="color:#10b981">${data.total_passed || 0}</span>
      <div class="stat-label">Passing</div>
    </div>
    <div class="stat-box">
      <span class="stat-num" style="color:#f59e0b">${data.total_tests || 0}</span>
      <div class="stat-label">Total Tests</div>
    </div>
    <div class="stat-box">
      <span class="stat-num" style="color:${(data.health_score || 0) >= 80 ? '#10b981' : '#f59e0b'}">${data.health_score || 0}%</span>
      <div class="stat-label">Health</div>
    </div>`;

  const resultsEl = document.getElementById('testResultsPanel');
  resultsEl.innerHTML = data.pages.map(p => `
    <div class="result-row">
      <span class="result-name">${escapeHtml(p.page_name)}</span>
      <span>
        <span style="color:var(--success)">✓${p.best_passed}</span>
        <span style="color:var(--text-dim)"> / ${p.best_total}</span>
      </span>
    </div>`).join('') || '<div class="loading-state">No results yet</div>';
}

// ── Monitor Actions ────────────────────────────────────────────────────────────

async function resumeSession() {
  if (!currentSession) { toast('No session selected', 'error'); return; }
  try {
    const r = await fetch(`${API}/api/resume/${currentSession}`, { method: 'POST' });
    const d = await r.json();
    toast(d.status === 'resumed' ? `Resuming from ${d.resuming_from}` : d.msg || d.status, 'info');
    connectMonitor();
  } catch (e) {
    toast('Resume failed: ' + e.message, 'error');
  }
}

function exportSession() {
  if (!currentSession) { toast('No session selected', 'error'); return; }
  window.location.href = `${API}/api/export/${currentSession}`;
  toast('Preparing ZIP download...', 'info');
}

function viewReport() {
  if (!currentSession) { toast('No session selected', 'error'); return; }
  window.open(`${API}/api/report/${currentSession}`, '_blank');
}

// ── Download Panel ─────────────────────────────────────────────────────────────

function renderDownloadPanel(sessionId, summary) {
  const el = document.getElementById('downloadPanel');
  if (!el) return;

  const pages = (summary && summary.pages) ? summary.pages : [];
  const validatedCount = pages.filter(p => p.status === 'VALIDATED').length;

  el.style.display = '';
  el.innerHTML = `
    <div class="card" style="border-color:var(--success);background:rgba(16,185,129,0.05)">
      <div class="card-header">
        <span class="card-title" style="color:var(--success)">✅ Pipeline Complete — Download Automation Suite</span>
        <span class="badge-success">${validatedCount}/${pages.length} Validated</span>
      </div>
      <p style="font-size:0.85rem;color:var(--text-muted);margin-bottom:1.25rem">
        Your automation tests are ready. Download the full ZIP to run independently with
        <code style="font-family:var(--mono);background:var(--surface2);padding:2px 6px;border-radius:4px">pytest</code>.
      </p>
      <div class="download-actions">
        <button class="btn-primary" onclick="downloadFullZip('${sessionId}')">
          <span>⬇</span> <span>Download Full ZIP (All Pages)</span>
        </button>
        <button class="btn-secondary" onclick="window.open('${API}/api/report/${sessionId}','_blank')">
          📊 Open HTML Report
        </button>
      </div>
      ${pages.length > 0 ? `
      <div style="margin-top:1.25rem">
        <div class="field-label" style="margin-bottom:0.75rem">Download by Page</div>
        <div class="per-page-downloads">
          ${pages.map(p => `
            <div class="page-dl-row">
              <span class="page-dl-name">
                <span class="page-dl-icon ${p.status === 'VALIDATED' ? 'icon-validated' : 'icon-failed'}">${p.status === 'VALIDATED' ? '✓' : '⚠'}</span>
                ${escapeHtml(p.page_name)}
                <span style="color:var(--text-dim);font-size:0.72rem">${p.best_passed}/${p.best_total} tests</span>
              </span>
              <span class="page-dl-btns">
                <button class="btn-xs" onclick="downloadFile('${sessionId}','${p.page_name}','pom')">POM</button>
                <button class="btn-xs" onclick="downloadFile('${sessionId}','${p.page_name}','test')">Tests</button>
                <button class="btn-xs" onclick="downloadFile('${sessionId}','${p.page_name}','conftest')">conftest</button>
              </span>
            </div>`).join('')}
        </div>
      </div>` : ''}
      <div class="setup-instructions" style="margin-top:1.25rem">
        <div class="field-label" style="margin-bottom:0.5rem">Run Locally</div>
        <pre style="font-size:0.75rem;line-height:1.7"># Extract ZIP
unzip session_${sessionId}.zip -d automation_tests/ && cd automation_tests/

# Install dependencies
pip install pytest playwright pytest-playwright pytest-html pytest-timeout

# Install browser
playwright install chromium

# Run all tests
pytest --html=report.html --self-contained-html -v</pre>
      </div>
    </div>`;
}

function downloadFullZip(sessionId) {
  window.location.href = `${API}/api/export/${sessionId}`;
  toast('Preparing full ZIP download...', 'success');
}

function downloadFile(sessionId, pageName, fileType) {
  window.location.href = `${API}/api/download/${sessionId}/${pageName}/${fileType}`;
  toast(`Downloading ${pageName} ${fileType}...`, 'info');
}

// ── Helpers ────────────────────────────────────────────────────────────────────

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function escapeAttr(str) {
  return String(str || '')
    .replace(/&/g, '&amp;').replace(/"/g, '&quot;')
    .replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function toast(msg, type = 'info') {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = `toast show ${type}`;
  setTimeout(() => el.classList.remove('show'), 3500);
}
