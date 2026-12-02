/* 开口 · 可视化控制台 前端逻辑（无依赖，原生 JS） */
'use strict';

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

let META = { config: {}, config_fields: [], steps: [] };
let currentStep = null;
let currentJob = null;
let polling = null;
let logAt = 0;
let picker = { target: null, dir: null, multi: false, selected: [] };

async function api(path, opts) {
  const r = await fetch(path, opts);
  const ct = r.headers.get('content-type') || '';
  if (ct.includes('json')) {
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || ('HTTP ' + r.status));
    return j;
  }
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r;
}
function post(path, body) {
  return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}

/* ---------- 导航 ---------- */
function bindTabs() {
  $$('nav button').forEach(b => b.addEventListener('click', () => {
    $$('nav button').forEach(x => x.classList.toggle('on', x === b));
    $$('.page').forEach(p => p.classList.toggle('on', p.id === 'tab-' + b.dataset.tab));
  }));
}

/* ---------- 配置页 ---------- */
function fieldHTML(f, val) {
  const id = 'cfg_' + f.key;
  if (f.type === 'select') {
    return `<div class="field"><label>${f.label}</label>
      <select id="${id}">${f.options.map(o => `<option ${String(val) === o ? 'selected' : ''}>${o}</option>`).join('')}</select>
      <div class="fh">${f.help}</div></div>`;
  }
  if (f.type === 'textarea') {
    return `<div class="field"><label>${f.label}</label>
      <textarea id="${id}">${val || ''}</textarea><div class="fh">${f.help}</div></div>`;
  }
  return `<div class="field"><label>${f.label}</label>
    <input id="${id}" type="text" value="${val == null ? '' : String(val).replace(/"/g, '&quot;')}">
    <div class="fh">${f.help}</div></div>`;
}
function renderConfig() {
  $('#configFields').innerHTML = META.config_fields.map(f => fieldHTML(f, META.config[f.key])).join('');
  renderCfgView();
}
function renderCfgView() {
  $('#cfgView').innerHTML = META.config_fields.map(f =>
    `<span class="badge">${f.label}: ${String(META.config[f.key] ?? '').slice(0, 60) || '（空）'}</span>`).join('');
}
async function saveConfig() {
  const cfg = {};
  for (const f of META.config_fields) {
    const el = $('#cfg_' + f.key);
    cfg[f.key] = f.type === 'number' ? Number(el.value) : el.value;
  }
  try {
    const r = await post('/api/config', cfg);
    META.config = r.config;
    renderCfgView();
    $('#cfgNote').textContent = '已保存到 tools/gui_config.json';
  } catch (e) { $('#cfgNote').textContent = '保存失败：' + e.message; }
}

/* ---------- 工作台 ---------- */
function renderSteps() {
  $('#steplist').innerHTML = META.steps.map(s =>
    `<button class="stepbtn ${s.id === (currentStep && currentStep.id) ? 'on' : ''}" data-id="${s.id}">${s.name}</button>`).join('');
  $$('.stepbtn').forEach(b => b.addEventListener('click', () => {
    currentStep = META.steps.find(s => s.id === b.dataset.id);
    renderSteps();
    renderStep();
  }));
}

function inputHTML(p) {
  const id = 'p_' + p.key;
  const req = p.required ? '<span class="req">*</span>' : '';
  const help = p.help ? `<div class="fh">${p.help}</div>` : '';
  const pickBtn = (kind) => `<button class="btn picker-btn" data-key="${p.key}" data-kind="${kind}" data-multi="${p.kind === 'files_multi'}">浏览…</button>`;
  let control;
  switch (p.kind) {
    case 'select':
      control = `<select id="${id}">${p.options.map(o => `<option value="${o}">${o}</option>`).join('')}</select>`;
      break;
    case 'flag':
      control = `<label class="row"><input id="${id}" type="checkbox" style="width:auto"> 是</label>`;
      break;
    case 'file':
      control = `<div class="picker"><input id="${id}" type="text" placeholder="文件路径">${pickBtn('file')}</div>`;
      break;
    case 'files_multi':
      control = `<div class="picker"><input id="${id}" type="text" placeholder="多个文件，用英文逗号分隔">${pickBtn('file')}</div>`;
      break;
    case 'number':
      control = `<input id="${id}" type="number" step="any">`;
      break;
    default:
      control = `<input id="${id}" type="text">`;
  }
  // 默认值：{{cfgkey}} 从配置取
  let def = p.default;
  if (typeof def === 'string' && def.startsWith('{{')) def = String(META.config[def.slice(2, -2)] ?? '');
  return `<div class="field"><label>${p.key} ${req}</label>${control}${help}</div>`;
}
function renderStep() {
  const s = currentStep;
  if (!s) return;
  $('#stepName').innerHTML = s.name;
  $('#stepDesc').textContent = s.desc;
  $('#stepFields').innerHTML = s.params.length ? s.params.map(inputHTML).join('') : '<div class="hint">这个步骤不需要参数。</div>';
  $$('.picker-btn').forEach(b => b.addEventListener('click', () => openPicker(b.dataset.key, b.dataset.kind, b.dataset.multi === 'true')));
  $('#btnOpenPage').style.display = s.page ? '' : 'none';
  $('#runNote').textContent = s.page ? '这个步骤用工具页操作，点「打开工具页」' : '参数与原命令行一致';
}

function collectParams() {
  const out = {};
  for (const p of currentStep.params) {
    const el = $('#p_' + p.key);
    if (!el) continue;
    let v;
    if (p.kind === 'flag') v = el.checked;
    else if (p.kind === 'files_multi') v = el.value.split(',').map(x => x.trim()).filter(Boolean);
    else v = el.value;
    if (v !== '' && v !== false && !(Array.isArray(v) && !v.length)) out[p.key] = v;
  }
  return out;
}

async function runStep() {
  if (!currentStep) return;
  for (const p of currentStep.params) {
    if (!p.required) continue;
    const el = $('#p_' + p.key);
    if (!el || !String(el.value).trim()) { alert('请填写必填项：' + p.key); el && el.focus(); return; }
  }
  try {
    const r = await post('/api/run', { step: currentStep.id, params: collectParams() });
    watchJob(r.job);
    $('#runNote').textContent = '已提交，任务号 ' + r.job;
  } catch (e) { $('#runNote').textContent = '启动失败：' + e.message; }
}

function watchJob(jid) {
  currentJob = jid;
  logAt = 0;
  $('#log').textContent = '';
  $('#jobStatus').innerHTML = '<span class="statusdot s-running"></span>运行中…';
  if (polling) clearInterval(polling);
  polling = setInterval(async () => {
    try {
      const j = await api('/api/job?id=' + encodeURIComponent(jid) + '&since=' + logAt);
      if (j.lines && j.lines.length) {
        const box = $('#log');
        j.lines.forEach(line => {
          const d = document.createElement('div');
          d.textContent = line;
          if (/error|traceback|失败|exception/i.test(line)) d.className = 'err';
          else if (/done|完成|没有问题|VOICE LINES DONE/i.test(line)) d.className = 'ok';
          box.appendChild(d);
        });
        logAt = j.total;
        box.scrollTop = box.scrollHeight;
      }
      if (j.status !== 'running') {
        clearInterval(polling); polling = null;
        const cls = j.status === 'done' ? 's-done' : 's-error';
        const txt = j.status === 'done' ? `完成（退出码 ${j.exit}）` : `失败（退出码 ${j.exit}）`;
        $('#jobStatus').innerHTML = `<span class="statusdot ${cls}"></span>${txt}`;
      }
    } catch (e) {
      $('#jobStatus').textContent = '日志拉取失败：' + e.message;
      clearInterval(polling); polling = null;
    }
  }, 600);
}

async function doctor() {
  try { const r = await api('/api/doctor'); watchJob(r.job); }
  catch (e) { alert(e.message); }
}

async function openPage() {
  if (!currentStep || !currentStep.page) return;
  try {
    const r = await post('/api/service', { step: currentStep.id, params: collectParams() });
    window.open(r.url, '_blank');
    $('#runNote').textContent = '工具页已启动：' + r.url;
  } catch (e) { $('#runNote').textContent = '启动失败：' + e.message; }
}
async function stopPage() {
  for (const page of ['recorder', 'audition']) {
    try { await post('/api/service/stop', { page }); } catch (e) {}
  }
  $('#runNote').textContent = '已关闭工具页服务';
}

/* ---------- 文件浏览器 ---------- */
function openPicker(key, kind, multi) {
  picker = { target: key, kind, multi, selected: [] };
  $('#pickTitle').textContent = (kind === 'dir' ? '选择目录' : '选择文件') + ' · ' + key;
  // 选文件时，「选择当前目录」会把文件夹塞进输入框，Windows 下 read_text 读目录报 PermissionError。
  // 文件模式禁用它，只能双击具体文件；目录模式才允许选当前目录。
  const chooseBtn = $('#pickChoose');
  chooseBtn.style.display = kind === 'dir' ? '' : 'none';
  $('#picker').classList.add('on');
  browse('');
}
async function browse(path) {
  try {
    const r = await api('/api/browse?path=' + encodeURIComponent(path));
    picker.dir = r.path;
    $('#pickPath').value = r.path;
    $('#pickHere').textContent = r.path;
    $('#pickList').innerHTML = r.items.map(it =>
      `<tr data-path="${it.path.replace(/"/g, '&quot;')}" data-dir="${it.dir}">
        <td>${it.dir ? '📁' : '🎵'} ${it.name}</td>
        <td>${it.dir ? '目录' : (it.size / 1024).toFixed(1) + ' KB'}</td></tr>`).join('') || '<tr><td>（空目录）</td><td></td></tr>';
    $('#pickList').querySelectorAll('tr[data-path]').forEach(tr =>
      tr.addEventListener('dblclick', () => {
        if (tr.dataset.dir === 'true') browse(tr.dataset.path);
        else choose(tr.dataset.path);
      }));
  } catch (e) { $('#pickList').innerHTML = `<tr><td>${e.message}</td><td></td></tr>`; }
}
function choose(path) {
  const input = $('#p_' + picker.target);
  if (picker.multi) {
    const val = input.value ? input.value.split(',').map(x => x.trim()).filter(Boolean) : [];
    if (!val.includes(path)) val.push(path);
    input.value = val.join(', ');
  } else {
    input.value = path;
    closePicker();
  }
}
function closePicker() { $('#picker').classList.remove('on'); $('#pickChoose').style.display = ''; }

/* ---------- 文档 ---------- */
async function loadDoc() {
  const name = $('#docSel').value;
  try {
    const r = await api('/api/doc?name=' + encodeURIComponent(name));
    $('#doc').textContent = r.text;
  } catch (e) { $('#doc').textContent = '读取失败：' + e.message; }
}

/* ---------- 其它 ---------- */
async function browseOutput() {
  const out = currentStep ? ($('#p_out') && $('#p_out').value) : '';
  await (async () => {
    $('#picker').classList.add('on');
    picker = { target: null, kind: 'dir', multi: false, selected: [] };
    $('#pickTitle').textContent = '输出目录';
    $('#pickChoose').style.display = '';   // 目录模式允许选当前目录
    await browse(out || '');
  })();
}

function bind() {
  bindTabs();
  $('#btnSaveConfig').addEventListener('click', saveConfig);
  $('#btnRun').addEventListener('click', runStep);
  $('#btnDoctor').addEventListener('click', doctor);
  $('#btnOpenPage').addEventListener('click', openPage);
  $('#btnStopPage').addEventListener('click', stopPage);
  $('#btnClearLog').addEventListener('click', () => { $('#log').textContent = ''; });
  $('#btnOutput').addEventListener('click', browseOutput);
  $('#btnLoadDoc').addEventListener('click', loadDoc);
  $('#pickClose').addEventListener('click', closePicker);
  $('#pickUp').addEventListener('click', () => browse($('#pickHere').textContent + '/..'));
  $('#pickPath').addEventListener('keydown', e => { if (e.key === 'Enter') browse($('#pickPath').value); });
  $('#pickClear').addEventListener('click', () => { if (picker.target) $('#p_' + picker.target).value = ''; closePicker(); });
  $('#pickChoose').addEventListener('click', () => {
    const d = $('#pickHere').textContent;
    if (picker.target) $('#p_' + picker.target).value = d;
    closePicker();
  });
}

(async function init() {
  bind();
  try {
    META = await api('/api/meta');
    currentStep = META.steps[4] || META.steps[0]; // 默认落在「克隆配音」
    renderConfig();
    renderSteps();
    renderStep();
  } catch (e) {
    document.body.innerHTML = '<p style="padding:40px;color:#c0392b">初始化失败：' + e.message + '</p>';
  }
})();
