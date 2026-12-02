/* 开口 · 可视化控制台 前端逻辑（无依赖，原生 JS） */
'use strict';

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

let META = { config: {}, config_fields: [], steps: [] };
let currentStep = null;
let currentJob = null;
let polling = null;
let logAt = 0;
let picker = { target: null, kind: null, multi: false, selected: [] };

/* ---------- 日志：保留历史，刷新页面也不丢 ---------- */
const LOG_KEY = 'kaikou_gui_log_v1';
let logRows = [];   // [{t: 文本, c: 样式类}]
function saveLog() { try { localStorage.setItem(LOG_KEY, JSON.stringify(logRows.slice(-2000))); } catch (e) {} }
function renderLog() {
  const box = $('#log'); if (!box) return;
  box.innerHTML = '';
  if (!logRows.length) { box.textContent = '（还没有任务。填好参数点「运行」后，日志会实时出现在这里。）'; return; }
  logRows.forEach(r => { const d = document.createElement('div'); d.textContent = r.t; if (r.c) d.className = r.c; box.appendChild(d); });
  box.scrollTop = box.scrollHeight;
}
function restoreLog() {
  try { const a = JSON.parse(localStorage.getItem(LOG_KEY) || '[]'); logRows = Array.isArray(a) ? a : []; }
  catch (e) { logRows = []; }
  renderLog();
}
function addLog(line, cls) {
  logRows.push({ t: line, c: cls || '' });
  if (logRows.length > 2000) logRows.shift();
  const box = $('#log');
  if (box) {
    if (box.textContent.startsWith('（还没有任务')) box.innerHTML = '';
    const d = document.createElement('div'); d.textContent = line; if (cls) d.className = cls;
    box.appendChild(d); box.scrollTop = box.scrollHeight;
  }
  saveLog();
}
function clearLog() { logRows = []; try { localStorage.removeItem(LOG_KEY); } catch (e) {} renderLog(); }

async function api(path, opts) {
  const r = await fetch(path, opts);
  const ct = r.headers.get('content-type') || '';
  if (ct.includes('json')) {
    let j;
    try { j = await r.json(); } catch (e) { throw new Error('HTTP ' + r.status); }
    if (!r.ok) throw new Error(j.error || ('HTTP ' + r.status));
    return j;
  }
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r;
}
function post(path, body) {
  return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// 路径类字段的语义标签，直接显示在输入框旁，避免「填目录还是文件」的困惑
const PATHKIND_LABEL = { file: '📄 文件', dir: '📁 目录', files_multi: '📄 多个文件', out: '📄/📁 输出' };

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
  const pk = f.pathkind;
  const ex = f.example || '';
  const kindTag = pk ? `<span class="pkind">${PATHKIND_LABEL[pk] || pk}</span>` : '';
  const fh = (extra) => `<div class="fh">${f.help ? esc(f.help) : ''}${ex ? `　例：<code>${esc(ex)}</code>` : ''}${extra || ''}</div>`;
  if (f.type === 'select') {
    return `<div class="field"><label>${esc(f.label)}${kindTag}</label>
      <select id="${id}">${f.options.map(o => `<option ${String(val) === o ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>
      ${fh()}</div>`;
  }
  if (f.type === 'textarea') {
    return `<div class="field"><label>${esc(f.label)}${kindTag}</label>
      <textarea id="${id}" placeholder="${esc(ex)}">${esc(val || '')}</textarea>${fh()}</div>`;
  }
  // 路径类配置也加浏览按钮（file=选具体文件，dir=选目录）
  if (pk) {
    return `<div class="field"><label>${esc(f.label)}${kindTag}</label>
      <div class="picker"><input id="${id}" type="text" placeholder="${esc(ex)}" value="${esc(val == null ? '' : val)}">
      <button class="btn picker-btn" data-key="${f.key}" data-kind="${esc(pk)}" data-multi="false" data-scope="cfg">浏览…</button></div>
      ${fh()}</div>`;
  }
  return `<div class="field"><label>${esc(f.label)}${kindTag}</label>
    <input id="${id}" type="text" placeholder="${esc(ex)}" value="${esc(val == null ? '' : val)}">
    ${fh()}</div>`;
}
function renderConfig() {
  $('#configFields').innerHTML = META.config_fields.map(f => fieldHTML(f, META.config[f.key])).join('');
  $$('#configFields .picker-btn').forEach(b =>
    b.addEventListener('click', () => openPicker(b.dataset.key, b.dataset.kind, b.dataset.multi === 'true', b.dataset.scope)));
  renderCfgView();
}
function renderCfgView() {
  $('#cfgView').innerHTML = META.config_fields.map(f =>
    `<span class="badge">${esc(f.label)}: ${esc(String(META.config[f.key] ?? '').slice(0, 60) || '（空）')}</span>`).join('');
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
    // 换了声音引擎后，产物目录（工程内的引擎层）变了，刷新左侧工程面板
    await refreshMeta();
  } catch (e) { $('#cfgNote').textContent = '保存失败：' + e.message; }
}

/* ---------- 工作台：步骤列表 ---------- */
function renderSteps() {
  $('#steplist').innerHTML = META.steps.map(s =>
    `<button class="stepbtn ${s.id === (currentStep && currentStep.id) ? 'on' : ''}" data-id="${s.id}">${esc(s.name)}</button>`).join('');
  $$('.stepbtn').forEach(b => b.addEventListener('click', () => {
    currentStep = META.steps.find(s => s.id === b.dataset.id);
    renderSteps();
    renderStep();
  }));
}

function inputHTML(p) {
  const id = 'p_' + p.key;
  const req = p.required ? '<span class="req">*</span>' : '';
  let def = p.default;
  if (typeof def === 'string' && def.startsWith('{{')) def = String(META.config[def.slice(2, -2)] ?? '');
  const defVal = Array.isArray(def) ? def.join(', ') : (def == null ? '' : String(def));
  const valAttr = (defVal && p.kind !== 'flag') ? ` value="${esc(defVal)}"` : '';
  const pk = p.pathkind || (['file', 'dir', 'files_multi'].includes(p.kind) ? p.kind : null);
  const ex = p.example || '';
  const kindTag = pk ? `<span class="pkind">${PATHKIND_LABEL[pk] || pk}</span>` : '';
  const ph = ex ? `例：${ex}` : (pk === 'dir' ? '目录路径' : pk ? '文件路径' : '');
  const help = `<div class="fh">${p.help ? esc(p.help) : ''}${defVal ? `　默认：<code>${esc(defVal)}</code>` : ''}${ex ? `　示例：<code>${esc(ex)}</code>` : ''}</div>`;
  const pickBtn = (kind) => `<button class="btn picker-btn" data-key="${p.key}" data-kind="${kind}" data-multi="${p.kind === 'files_multi' || pk === 'files_multi'}" data-scope="step">浏览…</button>`;
  // 输出类文本字段（out / dst / report…）：定位目录、或选已有文件覆盖，仍可手动补文件名
  const OUT_KEYS = ['out', 'dst', 'report', 'save_voice', 'save', 'timeline'];
  const isOut = p.kind === 'text' && OUT_KEYS.includes(p.key);
  let control;
  if (isOut) {
    control = `<div class="picker"><input id="${id}" type="text" placeholder="${esc(ph)}"${valAttr}>${pickBtn('out')}</div>`;
  } else switch (p.kind) {
    case 'select':
      control = `<select id="${id}">${p.options.map(o => `<option value="${esc(o)}"${String(o) === defVal ? ' selected' : ''}>${esc(o)}</option>`).join('')}</select>`;
      break;
    case 'flag':
      control = `<label class="row"><input id="${id}" type="checkbox" style="width:auto"${def ? ' checked' : ''}> 是</label>`;
      break;
    case 'file':
    case 'files_multi':
      control = `<div class="picker"><input id="${id}" type="text" placeholder="${esc(ph)}"${valAttr}>${pickBtn(p.kind === 'files_multi' ? 'file' : (pk || 'file'))}</div>`;
      break;
    case 'dir':
      control = `<div class="picker"><input id="${id}" type="text" placeholder="${esc(ph)}"${valAttr}>${pickBtn('dir')}</div>`;
      break;
    case 'number':
      control = `<input id="${id}" type="number" step="any" placeholder="${esc(ex)}"${valAttr}>`;
      break;
    default:
      if (pk) control = `<div class="picker"><input id="${id}" type="text" placeholder="${esc(ph)}"${valAttr}>${pickBtn(pk)}</div>`;
      else control = `<input id="${id}" type="text" placeholder="${esc(ex)}"${valAttr}>`;
  }
  return `<div class="field" data-advanced="${p.advanced ? '1' : '0'}"><label>${esc(p.label || p.key)} ${req}${kindTag}</label>${control}${help}</div>`;
}

function renderStep() {
  const s = currentStep;
  if (!s) return;
  $('#stepName').innerHTML = esc(s.name);
  $('#stepDesc').textContent = s.desc || '';
  const guide = s.guide || '';
  $('#stepGuide').style.display = guide ? '' : 'none';
  $('#stepGuide').textContent = guide;
  const why = s.why || '';
  $('#stepWhy').style.display = why ? '' : 'none';
  $('#stepWhyText').textContent = why;
  const fid = s.fidelity || '';
  $('#stepFidelity').style.display = fid ? '' : 'none';
  $('#stepFidelityText').textContent = fid;

  const basic = s.params.filter(p => !p.advanced);
  const advanced = s.params.filter(p => p.advanced);
  let html = '';
  if (basic.length) html += basic.map(inputHTML).join('');
  else if (!advanced.length) html = '<div class="hint">这个步骤不需要参数，直接点「运行」。</div>';
  if (advanced.length) {
    html += `<details class="adv"><summary>高级参数（${advanced.length} 项，一般不用动）</summary>
      <div class="fields">${advanced.map(inputHTML).join('')}</div></details>`;
  }
  $('#stepFields').innerHTML = html;

  $$('#stepFields .picker-btn').forEach(b => b.addEventListener('click', () => openPicker(b.dataset.key, b.dataset.kind, b.dataset.multi === 'true', b.dataset.scope)));
  $('#btnOpenPage').style.display = s.page ? '' : 'none';
  $('#btnAutofill').style.display = s.params.length ? '' : 'none';
  $('#btnScriptTool').style.display = (s.id === 'ref_prep' || s.id === 'voice' || s.id === 'lint' || s.id === 'timeline') ? '' : 'none';
  setNote(s.page ? '这个步骤用工具页操作，点「打开工具页」' : '参数已按中文标注，看不懂的直接「一键填充」');
}

/* ---------- 一键填充 / 稿子助手 ---------- */
function setValues(suggest) {
  let n = 0;
  for (const [k, v] of Object.entries(suggest)) {
    const el = $('#p_' + k);
    if (!el) continue;
    if (Array.isArray(v)) {
      el.value = v.join(', ');
    } else {
      if (el.type === 'checkbox') el.checked = !!v;
      else el.value = v;
    }
    n++;
  }
  return n;
}
async function autofill() {
  if (!currentStep) return;
  try {
    const r = await api('/api/autofill?step=' + encodeURIComponent(currentStep.id));
    const keys = Object.keys(r);
    if (!keys.length) { setNote('没有探测到可填充的文件。先去「录音页」录几条，或把稿子/录音放进工作目录。'); return; }
    const n = setValues(r);
    setNote(`已自动填好 ${n} 项（${keys.join('、')}）。有不对的可以手动改。`);
  } catch (e) { setNote('填充失败：' + e.message); }
}

let scriptTool = { src: '', lines: [], out: '' };
function projectScriptOut() {
  // 拆好的稿子存到当前项目根目录；没建工程就存工作目录根的 script.txt
  const d = META && META.discover;
  const pd = d && d.project_dir;
  return pd ? (pd.replace(/\\/g, '/') + '/script.txt') : 'script.txt';
}
async function openScriptTool() {
  $('#scriptModal').classList.add('on');
  const cur = $('#p_script') && $('#p_script').value;
  $('#scrSource').value = cur || '';
  $('#scrOut').value = projectScriptOut();
  $('#scrResult').innerHTML = '<div class="hint">先选一个 .txt 稿子（可以是整段文字），点「拆句预览」。</div>';
  $('#scrMsg').textContent = '';
  scriptTool = { src: '', lines: [], out: '' };
}
function closeScriptTool() { $('#scriptModal').classList.remove('on'); }
async function splitPreview(save) {
  try {
    const body = { path: $('#scrSource').value.trim() };
    if (save) body.out = $('#scrOut').value.trim();
    const r = await post('/api/script/split', body);
    scriptTool.lines = r.lines;
    scriptTool.out = r.path;
    $('#scrCount').textContent = `拆成 ${r.count} 行`;
    $('#scrResult').innerHTML = r.lines.map((l, i) => `<div class="scr-line"><span>${i + 1}</span>${esc(l)}</div>`).join('');
    $('#scrMsg').textContent = save
      ? `已保存为 ${r.path}。回到步骤，稿子框已自动填好。`
      : '预览完成。确认无误后点「拆句并保存」，会生成一句一行的新 txt。';
    if (save && r.path) {
      const el = $('#p_script');
      if (el) el.value = r.path;
    }
  } catch (e) { $('#scrMsg').textContent = '失败：' + e.message; }
}

/* ---------- 收集 / 运行 ---------- */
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
function setNote(t) { $('#runNote').textContent = t; }

async function runStep() {
  if (!currentStep) return;
  if (currentStep.page) { await openPage(); return; }
  try {
    const r = await post('/api/run', { step: currentStep.id, params: collectParams() });
    watchJob(r.job);
    setNote('已提交，任务号 ' + r.job + (r.lang_note ? ' · ' + r.lang_note : ''));
    $('#runErr').style.display = 'none';
  } catch (e) {
    let msg = e.message;
    setNote('启动失败');
    $('#runErr').style.display = '';
    $('#runErr').innerHTML = '<b>参数有问题，改一下再跑：</b><br>' + esc(msg).replace(/；/g, '<br>');
  }
}

function watchJob(jid) {
  currentJob = jid;
  logAt = 0;
  addLog('——— 新任务 ' + jid + ' 开始 ———');
  $('#jobStatus').innerHTML = '<span class="statusdot s-running"></span>运行中…';
  if (polling) clearInterval(polling);
  polling = setInterval(async () => {
    try {
      const j = await api('/api/job?id=' + encodeURIComponent(jid) + '&since=' + logAt);
      if (j.lines && j.lines.length) {
        j.lines.forEach(line => {
          let cls = '';
          if (/error|traceback|失败|exception|assert/i.test(line)) cls = 'err';
          else if (/done|完成|没有问题|VOICE LINES DONE/i.test(line)) cls = 'ok';
          addLog(line, cls);
        });
        logAt = j.total;
      }
      if (j.status !== 'running') {
        clearInterval(polling); polling = null;
        const cls = j.status === 'done' ? 's-done' : 's-error';
        const txt = j.status === 'done' ? `完成（退出码 ${j.exit}）` : `失败（退出码 ${j.exit}）`;
        $('#jobStatus').innerHTML = `<span class="statusdot ${cls}"></span>${txt}`;
        if (j.status === 'done') setNote('✅ 这一步完成了。看左边步骤列表，继续下一步。');
        else setNote('❌ 这一步失败了。看下面红色日志找原因，常见原因在「使用说明 → 常见问题」。');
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
    setNote('工具页已启动：' + r.url);
  } catch (e) { setNote('启动失败：' + e.message); }
}
async function stopPage() {
  for (const page of ['recorder', 'audition']) {
    try { await post('/api/service/stop', { page }); } catch (e) {}
  }
  setNote('已关闭工具页服务');
}

/* ---------- 工程 / 项目 ---------- */
function projMsg(t, err) {
  const el = $('#projMsg'); if (!el) return;
  el.textContent = t || ''; el.className = 'pmsg' + (err ? ' err' : '');
}
function renderProjects(meta) {
  const ps = meta && meta.projects ? meta.projects : null;
  if (!ps) return;
  const act = ps.active;
  const eng = ps.engine || (META.config && META.config.tts_engine) || 'qwen';
  const root = ps.root || '';
  const ell = (ps.projects || []).find(p => p.name === act);
  if (act) {
    const dir = ps.active_dir || (root + '\\' + act + '\\' + eng);
    const others = (ell && ell.engines || []).filter(e => e !== eng);
    const otherTip = others.length ? `<br>此工程还做过：<b>${others.map(esc).join('、')}</b>（切到对应引擎可接着做/对比）` : '';
    $('#projActive').innerHTML = `当前工程：<b>${esc(act)}</b>　当前引擎：<b>${esc(eng)}</b><br>产物存入 <code>${esc(dir)}</code>${otherTip}`;
    $('#projActive').classList.remove('stale');
  } else if (ps.stale_active) {
    const inEng = (ps.stale_in || []).length
      ? `（这个工程在引擎 ${ps.stale_in.map(esc).join('、')} 下，切到对应引擎即可继续）` : '（原工程已删除）';
    $('#projActive').innerHTML = `当前：未初始化　<span class="stale-tip">⚠ 原来的工程「${esc(ps.stale_active)}」${inEng}</span>`;
    $('#projActive').classList.add('stale');
  } else {
    $('#projActive').innerHTML = `当前：未初始化（产物直接放工作目录）`;
    $('#projActive').classList.remove('stale');
  }
  const sel = $('#projSelect');
  const names = (ps.projects || []).map(p => {
    const tag = (p.legacy ? '（旧格式）' : '') + ((p.engines || []).length ? '（' + p.engines.join('/') + '）' : '');
    return { name: p.name, label: p.name + tag };
  });
  sel.innerHTML = names.length
    ? names.map(x => `<option value="${esc(x.name)}"${x.name === act ? ' selected' : ''}>${esc(x.label)}</option>`).join('')
    : `<option value="">（还没有工程，先在上面新建一个）</option>`;
}
async function refreshMeta() {
  META = await api('/api/meta');
  renderProjects(META);
  renderSteps();
  renderStep();
}
async function projectInit() {
  const name = $('#projName').value.trim();
  let text = $('#projScript').value;
  let script_path = '';
  const MK = '⟪从文件导入⟫';
  if (text.trim().startsWith(MK)) { script_path = text.trim().slice(MK.length).trim(); text = ''; }
  if (!name) { projMsg('请先填写工程名', true); return; }
  try {
    const r = await post('/api/project/init', { name, text, script_path });
    projMsg(`已创建工程「${r.name}」（引擎 ${r.engine || 'qwen'}）：${r.dir}${r.script ? '，稿子 ' + r.script : '（稿子留空，稍后填）'}`);
    $('#projName').value = '';
    $('#projScript').value = '';
    await refreshMeta();
    setNote(`已切到工程「${r.name}」。现在点「✨ 一键填充」会自动带入该工程目录。`);
  } catch (e) { projMsg('新建失败：' + e.message, true); }
}
async function projectSwitch() {
  const name = $('#projSelect').value;
  if (!name) { projMsg('没有可切换的工程', true); return; }
  try {
    await post('/api/project/activate', { name });
    projMsg(`已切换到工程「${name}」`);
    await refreshMeta();
    setNote(`已切到工程「${name}」。点「✨ 一键填充」带入该工程目录。`);
  } catch (e) { projMsg('切换失败：' + e.message, true); }
}
let projScriptPickerMode = false;
function openProjScriptPicker() {
  projScriptPickerMode = true;
  picker = { target: null, kind: 'file', multi: false, selected: [] };
  $('#pickTitle').textContent = '选一个稿子 txt（双击直接导入）';
  $('#pickChoose').textContent = '导入该 txt';
  $('#pickChoose').style.display = '';
  $('#pickSelectAll').style.display = 'none';
  $('#pickMsg').textContent = '双击文件直接导入；或选中后点「导入该 txt」。';
  $('#picker').classList.add('on');
  browse('');
}

/* ---------- 文件浏览器 ---------- */
// 输入框 id：步骤参数是 p_<key>，配置页是 cfg_<key>（由 picker.scope 区分）
function inputEl(key) { return $('#' + (picker.scope === 'cfg' ? 'cfg_' : 'p_') + key); }
function paramLabel(key) {
  if (picker.scope === 'cfg') {
    const f = META.config_fields.find(f => f.key === key);
    return f ? f.label : key;
  }
  for (const p of (currentStep ? currentStep.params : [])) if (p.key === key) return p.label || key;
  return key;
}
function pathBasename(v) {
  v = String(v || '').trim();
  const i = Math.max(v.lastIndexOf('/'), v.lastIndexOf('\\'));
  return i >= 0 ? v.slice(i + 1) : v;
}
function startDirFor(key, scope) {
  const el = $('#' + (scope === 'cfg' ? 'cfg_' : 'p_') + key);
  const v = el ? el.value.trim() : '';
  const i = Math.max(v.lastIndexOf('/'), v.lastIndexOf('\\'));
  return i >= 0 ? v.slice(0, i) : '';
}
function joinPath(dir, name) {
  const sep = (dir.includes('/') && !dir.includes('\\')) ? '/' : '\\';
  return dir.replace(/[\\\/]+$/, '') + sep + name;
}
function openPicker(key, kind, multi, scope) {
  const el = $('#' + (scope === 'cfg' ? 'cfg_' : 'p_') + key);
  const base = kind === 'out' ? pathBasename(el ? el.value : '') : '';
  picker = { target: key, kind, multi, selected: [], basename: base, scope: scope || 'step' };
  const titles = { dir: '选择目录', file: '选择文件', out: '选择输出位置' };
  $('#pickTitle').textContent = (titles[kind] || '选择') + ' · ' + paramLabel(key);
  $('#pickChoose').textContent = kind === 'dir' ? '选择当前目录'
    : (kind === 'out' ? '确定（填入当前目录）' : '确定（用选中的文件）');
  $('#pickChoose').style.display = '';
  $('#pickSelectAll').style.display = multi ? '' : 'none';
  $('#pickMsg').textContent = kind === 'dir'
    ? '双击进入目录，点「选择当前目录」确认。'
    : (kind === 'out'
        ? (base ? `双击进入目标目录，点「确定」填入「当前目录/${base}」；也可单击一个已有文件覆盖它。想只填目录就把上面的文件名清掉。`
                : '双击进入目标目录，点「确定」填入当前目录路径。')
        : (multi ? '单击文件可多选，或点「全选本目录文件」；选完点「确定」。' : '单击文件即选中，再点「确定」；双击也可直接选中。'));
  $('#picker').classList.add('on');
  browse(kind === 'out' ? startDirFor(key, picker.scope) : (el && el.value.trim() ? startDirFor(key, picker.scope) : ''));
}
async function browse(path) {
  // pickList 必须是 table/tbody，否则浏览器会剥离 tr/td，导致无法选中文件
  const listEl = $('#pickList');
  if (listEl.tagName !== 'TABLE') throw new Error('文件列表容器异常，请刷新页面');
  try {
    const r = await api('/api/browse?path=' + encodeURIComponent(path));
    picker.dir = r.path;
    $('#pickPath').value = r.path;
    $('#pickHere').textContent = r.path;
    // 盘符快捷跳转（本机所有磁盘）——让其他磁盘的文件也能选
    if (r.drives && r.drives.length) {
      $('#pickDrives').innerHTML = r.drives.map(d =>
        `<button class="btn" data-drive="${esc(d)}">${esc(d)}</button>`).join('');
      $('#pickDrives').querySelectorAll('button[data-drive]').forEach(b =>
        b.addEventListener('click', () => browse(b.dataset.drive)));
    }
    $('#pickList').innerHTML = r.items.map(it =>
      `<tr data-path="${esc(it.path)}" data-dir="${it.dir}" data-name="${esc(it.name)}">
        <td>${it.dir ? '📁' : (/\.(wav|mp3|m4a|flac)$/i.test(it.name) ? '🎵' : '📄')} ${esc(it.name)}</td>
        <td>${it.dir ? '目录' : (it.size / 1024).toFixed(1) + ' KB'}</td></tr>`).join('') || '<tr><td>（空目录）</td><td></td></tr>';
    $('#pickList').querySelectorAll('tr[data-path]').forEach(tr => {
      tr.addEventListener('click', () => {
        if (tr.dataset.dir === 'true') return;          // 目录：单击只高亮，双击才进入
        if (picker.kind === 'dir') return;
        if (picker.multi) toggleSelect(tr);
        else { picker.selected = [tr.dataset.path]; highlight(); $('#pickMsg').textContent = '已选：' + tr.dataset.name + '（点「确定」写入）'; }
      });
      tr.addEventListener('dblclick', () => {
        if (tr.dataset.dir === 'true') browse(tr.dataset.path);   // 目录双击进入
        else if (picker.kind === 'file' || picker.kind === 'out') { // 文件双击 = 选中并直接确定
          if (picker.multi) toggleSelect(tr); else picker.selected = [tr.dataset.path];
          if (scriptPickerMode) {
            $('#scrSource').value = tr.dataset.path;
            scriptPickerMode = false; closePicker(); openScriptTool();
            return;
          }
          if (projScriptPickerMode) {
            $('#projScript').value = '⟪从文件导入⟫ ' + tr.dataset.path;
            projScriptPickerMode = false; closePicker();
            projMsg('已选稿子：' + tr.dataset.path + '，点「新建工程」即导入');
            return;
          }
          applySelection(); closePicker();
        }
      });
    });
    highlight();
  } catch (e) { $('#pickList').innerHTML = `<tr><td>${esc(e.message)}</td><td></td></tr>`; }
}
function highlight() {
  $('#pickList').querySelectorAll('tr[data-path]').forEach(tr =>
    tr.classList.toggle('sel', picker.selected.includes(tr.dataset.path)));
}
function fileRows() {
  return Array.from($('#pickList').querySelectorAll('tr[data-path]'));
}
function toggleSelect(tr) {
  const i = picker.selected.indexOf(tr.dataset.path);
  if (i < 0) picker.selected.push(tr.dataset.path); else picker.selected.splice(i, 1);
  highlight();
  $('#pickMsg').textContent = picker.selected.length ? `已选 ${picker.selected.length} 个文件（点「确定」写入）` : '单击文件可多选，或点「全选本目录文件」';
}
function selectAllFiles() {
  const files = Array.from($('#pickList').querySelectorAll('tr[data-dir="false"]')).map(tr => tr.dataset.path);
  if (!files.length) { $('#pickMsg').textContent = '当前目录没有文件'; return; }
  picker.selected = files.slice();
  highlight();
  $('#pickMsg').textContent = `已选 ${files.length} 个文件（点「确定」写入）`;
}
function applySelection() {
  const input = picker.target ? inputEl(picker.target) : null;
  if (!input || !picker.selected.length) return;
  input.value = picker.selected.join(', ');
}
function closePicker() {
  $('#picker').classList.remove('on');
  $('#pickSelectAll').style.display = 'none';
  $('#pickNewFolderBox').style.display = 'none';
  $('#pickMsg').textContent = '';
}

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
  $('#picker').classList.add('on');
  picker = { target: null, kind: 'dir', multi: false, selected: [] };
  $('#pickTitle').textContent = '输出目录（双击进入，点「选择当前目录」确认）';
  $('#pickChoose').textContent = '选择当前目录';
  $('#pickChoose').style.display = '';
  $('#pickSelectAll').style.display = 'none';
  $('#pickMsg').textContent = '';
  await browse(out || '');
}

function bind() {
  bindTabs();
  $('#btnSaveConfig').addEventListener('click', saveConfig);
  $('#btnRun').addEventListener('click', runStep);
  $('#btnDoctor').addEventListener('click', doctor);
  $('#btnOpenPage').addEventListener('click', openPage);
  $('#btnStopPage').addEventListener('click', stopPage);
  $('#btnClearLog').addEventListener('click', clearLog);
  $('#btnOutput').addEventListener('click', browseOutput);
  $('#btnLoadDoc').addEventListener('click', loadDoc);
  $('#btnAutofill').addEventListener('click', autofill);
  $('#btnScriptTool').addEventListener('click', openScriptTool);
  $('#btnProjInit').addEventListener('click', projectInit);
  $('#btnProjSwitch').addEventListener('click', projectSwitch);
  $('#btnProjRefresh').addEventListener('click', async () => { try { await refreshMeta(); projMsg('工程列表已刷新'); } catch (e) { projMsg('刷新失败：' + e.message, true); } });
  $('#btnProjScriptPick').addEventListener('click', openProjScriptPicker);
  $('#scrClose').addEventListener('click', closeScriptTool);
  $('#scrPreview').addEventListener('click', () => splitPreview(false));
  $('#scrSave').addEventListener('click', () => splitPreview(true));
  $('#scrPick').addEventListener('click', async () => {
    // 复用主浏览器：先关稿子助手，选完把路径写回来
    closeScriptTool();
    openPickerForScript();
  });
  $('#pickClose').addEventListener('click', () => { closePicker(); if (scriptPickerMode) { scriptPickerMode = false; openScriptTool(); } if (projScriptPickerMode) projScriptPickerMode = false; });
  $('#pickUp').addEventListener('click', () => browse($('#pickHere').textContent + '/..'));
  $('#pickPath').addEventListener('keydown', e => { if (e.key === 'Enter') browse($('#pickPath').value); });
  $('#pickClear').addEventListener('click', () => {
    if (scriptPickerMode) { $('#scrSource').value = ''; scriptPickerMode = false; closePicker(); openScriptTool(); return; }
    if (projScriptPickerMode) { $('#projScript').value = ''; projScriptPickerMode = false; closePicker(); return; }
    picker.selected = []; highlight();
    if (picker.target) inputEl(picker.target).value = '';
    $('#pickMsg').textContent = '已清空';
  });
  // 确定按钮：文件模式用选中的文件；目录模式用当前目录；输出模式用选中文件或「当前目录/原文件名」
  $('#pickChoose').addEventListener('click', () => {
    if (scriptPickerMode) { $('#scrSource').value = $('#pickHere').textContent; scriptPickerMode = false; closePicker(); openScriptTool(); return; }
    if (projScriptPickerMode) {
      const p = picker.selected[0] || '';
      $('#projScript').value = p ? '⟪从文件导入⟫ ' + p : '';
      projScriptPickerMode = false; closePicker();
      projMsg(p ? '已选稿子：' + p + '，点「新建工程」即导入' : '未选文件');
      return;
    }
    if (picker.kind === 'dir') { if (picker.target) inputEl(picker.target).value = $('#pickHere').textContent; }
    else if (picker.kind === 'out') {
      if (picker.selected.length) { applySelection(); }  // 选中了已有文件，覆盖它
      else if (picker.target) {
        const dir = $('#pickHere').textContent;
        inputEl(picker.target).value = picker.basename ? joinPath(dir, picker.basename) : dir;
      }
    }
    else { if (!picker.selected.length) { $('#pickMsg').textContent = '请先单击选中一个文件'; return; } applySelection(); }
    closePicker();
  });
  $('#pickSelectAll').addEventListener('click', selectAllFiles);
  $('#pickNewFolder').addEventListener('click', () => toggleNewFolder(true));
  $('#pickNewCancel').addEventListener('click', () => toggleNewFolder(false));
  $('#pickNewOk').addEventListener('click', confirmNewFolder);
  $('#pickNewName').addEventListener('keydown', e => { if (e.key === 'Enter') confirmNewFolder(); });
}

/* 在当前浏览目录新建文件夹：内联输入框，不依赖原生 prompt */
function toggleNewFolder(show) {
  $('#pickNewFolderBox').style.display = show ? '' : 'none';
  if (show) { $('#pickNewName').value = ''; $('#pickNewName').focus(); }
}
async function confirmNewFolder() {
  const dir = $('#pickHere').textContent;
  const name = $('#pickNewName').value.trim();
  if (!dir) { $('#pickMsg').textContent = '先进入一个目录再新建'; return; }
  if (!name) { $('#pickMsg').textContent = '请输入文件夹名'; $('#pickNewName').focus(); return; }
  try {
    const r = await post('/api/mkdir', { parent: dir, name });
    toggleNewFolder(false);
    $('#pickMsg').textContent = '已新建：' + r.path;
    await browse(r.path);   // 建完进入新目录
  } catch (e) { $('#pickMsg').textContent = '新建失败：' + e.message; }
}

let scriptPickerMode = false;
function openPickerForScript() {
  scriptPickerMode = true;
  picker = { target: null, kind: 'file', multi: false, selected: [] };
  $('#pickTitle').textContent = '选稿子 txt（双击文件直接选中）';
  $('#pickChoose').textContent = '确定（用当前目录）';
  $('#pickChoose').style.display = '';
  $('#pickSelectAll').style.display = 'none';
  $('#pickMsg').textContent = '双击文件直接选中并返回；或进入目录后点「确定」。';
  $('#picker').classList.add('on');
  browse('');
}

(async function init() {
  bind();
  restoreLog();
  try {
    META = await api('/api/meta');
    currentStep = META.steps.find(s => s.id === 'ref_prep') || META.steps[0];
    renderProjects(META);
    renderConfig();
    renderSteps();
    renderStep();
  } catch (e) {
    document.body.innerHTML = '<p style="padding:40px;color:#c0392b">初始化失败：' + e.message + '</p>';
  }
})();
