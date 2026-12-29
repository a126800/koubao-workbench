/* 爆款口播工作台 · 前端 */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

const S = {
  tab: 'scripts', kind: '', scripts: [], assets: [],
  sel: null, selKind: null, edl: [], job: null,
  ratio: '9:16', quality: '1080p',
};

/* ---------- 通用 ---------- */
async function api(path, opt) {
  const r = await fetch(path, opt);
  const t = await r.text();
  try { return JSON.parse(t); } catch { return { error: t }; }
}
function toast(msg, err = false) {
  const el = $('#toast');
  el.textContent = msg;
  el.className = 'toast on' + (err ? ' err' : '');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.className = 'toast', 2600);
}
function copy(text) {
  navigator.clipboard?.writeText(text).then(
    () => toast('已复制 ' + text.length + ' 字'),
    () => toast('复制失败', true));
}
const esc = s => (s || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

/* ---------- 数据 ---------- */
async function loadStats() {
  const d = await api('/api/stats');
  $('#st-scripts').textContent = '文案 ' + (d.scripts || 0);
  $('#st-rewrites').textContent = '二创 ' + (d.rewrites || 0);
  $('#st-images').textContent = '图片 ' + (d.images || 0);
  $('#st-clips').textContent = '视频 ' + (d.clips || 0);
  if (d.main && !$('#main').value) $('#main').placeholder = d.main;
}

async function loadList() {
  const box = $('#list');
  box.classList.toggle('grid', S.tab === 'assets');
  if (S.tab === 'scripts') {
    const rows = await api('/api/scripts?limit=60' + (S.kind ? '&kind=' + S.kind : ''));
    S.scripts = Array.isArray(rows) ? rows : [];
    if (!S.scripts.length) { box.innerHTML = '<div class="empty">文案库是空的 · 粘一条链接解析</div>'; return; }
    box.innerHTML = S.scripts.map((r, i) => `
      <article class="card ${S.sel === r.id && S.selKind === 'script' ? 'sel' : ''}" style="--i:${i}"
               data-id="${r.id}" data-kind="script">
        <button class="del" title="删除这条文案">×</button>
        <div class="k"><b>#${r.id}</b><span>${r.kind === 'rewrite' ? '二创' : '原片'}</span>
          <span>·</span><span>${(r.title || '').slice(0, 18)}</span></div>
        <p class="t">${esc(r.t)}</p>
        <div class="m"><span>${(r.duration || 0).toFixed ? (r.duration || 0).toFixed(1) : r.duration}s</span>
          <span>${r.author || ''}</span></div>
      </article>`).join('');
  } else {
    const rows = await api('/api/assets' + (S.kind ? '?kind=' + S.kind : ''));
    S.assets = Array.isArray(rows) ? rows : [];
    if (!S.assets.length) { box.innerHTML = '<div class="empty">素材库是空的 · 解析一条链接就会自动抠图切片</div>'; return; }
    box.innerHTML = S.assets.map((a, i) => `
      <article class="card acard ${S.sel === a.id && S.selKind === 'asset' ? 'sel' : ''}" style="--i:${i}"
               data-id="${a.id}" data-kind="asset">
        <button class="del" title="删除这个素材">×</button>
        <div style="position:relative;height:172px;overflow:hidden;background:#0a0d11">
          <img loading="lazy" src="${a.url}" alt=""
               style="position:absolute;inset:0;width:100%;height:172px;object-fit:cover;display:block">
          <span style="position:absolute;left:8px;top:8px;font-size:10px;padding:3px 8px;border-radius:999px;
                background:rgba(4,8,10,.72);border:1px solid rgba(255,255,255,.14);color:#e9eef5">
            ${a.kind === 'clip' ? '视频' : '图片'} · ${(a.t0 || 0).toFixed(1)}s</span>
        </div>
        <div class="meta"><div class="tags">${esc((a.tags || '').slice(0, 26) || '无标签')}</div></div>
      </article>`).join('');
  }
}

/* ---------- 选择 ---------- */
async function select(id, kind) {
  S.sel = id; S.selKind = kind;
  $$('.card').forEach(c => c.classList.toggle('sel', +c.dataset.id === id && c.dataset.kind === kind));
  if (kind === 'script') {
    const d = await api('/api/script/' + id);
    S.cur = d;
    $('#cur-id').textContent = '#' + id;
    $('#cur-text').textContent = d.text || '';
    if (d.words && d.words.length) S.srt = '';
  } else {
    const a = S.assets.find(x => x.id === id);
    if (!a) return;
    S.cur = a;
    $('#cur-id').textContent = '素材 #' + id;
    $('#cur-text').textContent = `[${a.kind}] ${a.t0.toFixed(2)}s–${a.t1.toFixed(2)}s\n${a.tags || ''}`;
    openAsset(a);
  }
}

function openAsset(a) {
  $('#modal-body').innerHTML = `
    <h3>素材 #${a.id} · ${a.kind === 'clip' ? '视频切片' : '关键帧'}</h3>
    <div class="kv"><span>时间 ${a.t0.toFixed(2)}–${a.t1.toFixed(2)}s</span>
      <span>${a.width}×${a.height}</span><span>dhash ${a.dhash || '-'}</span></div>
    ${a.kind === 'clip'
      ? `<video src="${a.url}" controls playsinline></video>`
      : `<img src="${a.url}" alt="">`}
    <div class="kv" style="margin-top:10px"><span>${esc(a.tags || '')}</span></div>`;
  $('#modal').classList.add('on');
}

/* ---------- 任务 ---------- */
async function runJob(path, body, label) {
  const r = await api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (r.error) return toast(r.error, true);
  S.job = r.job_id;
  log('>> ' + label + ' · job ' + r.job_id);
  poll();
}
let pollTimer = null;
async function poll() {
  clearTimeout(pollTimer);
  if (!S.job) return;
  const j = await api('/api/jobs/' + S.job);
  if (j.log) log(j.log.join('\n'));
  if (j.status === 'running') { pollTimer = setTimeout(poll, 1200); return; }
  if (j.status === 'failed') { log('!! ' + j.error); toast('失败：' + (j.error || '').slice(0, 60), true); return; }
  log('== 完成 ' + (j.elapsed || '') + 's');
  if (j.kind === 'render' || j.kind === 'matrix' || j.kind === 'produce') {
    const res = j.result;
    const file = Array.isArray(res) ? res[0] : res;
    if (file && file.url) play(file.url);
    if (Array.isArray(res) && res.length) toast('六联出片 ' + res.length + ' 条');
    else toast(j.kind === 'produce' ? '配音+数字人+出片 完成' : '出片完成');
  } else if (j.kind === 'ingest') {
    toast('入库完成'); loadStats(); loadList();
  } else if (j.kind === 'rewrite') {
    toast('二创完成'); loadStats(); S.tab = 'scripts'; S.kind = 'rewrite'; syncTabs(); loadList();
  } else if (j.kind === 'plan') {
    toast('匹配完成');
  } else if (j.kind === 'clone') {
    const nm = (j.result && j.result.name) || '';
    toast('音色克隆完成' + (nm ? '：' + nm : ''));
    loadSettings();
  }
}
function log(t) {
  const el = $('#log');
  el.textContent = t.split('\n').slice(-120).join('\n');
  el.scrollTop = el.scrollHeight;
}

/* ---------- 设置：配音 / 数字人 ---------- */
async function loadSettings() {
  const s = await api('/api/settings');
  if (s.error) return;
  S.cfg = s;
  const voice = $('#cfg-voice');
  const vopts = Object.entries(s.voices || {});
  for (const c of (s.cloned || [])) vopts.push([c.id, '克隆 · ' + c.name]);
  voice.innerHTML = vopts.map(([k, v]) =>
    `<option value="${esc(k)}" ${k === s.voice ? 'selected' : ''}>${esc(v)}</option>`).join('');
  const mot = $('#cfg-motion');
  mot.innerHTML = Object.entries(s.motions || {}).map(([k, v]) =>
    `<option value="${k}" ${k === s.motion ? 'selected' : ''}>${esc(v)}</option>`).join('');
  $('#cfg-ai').placeholder = s.ai_set ? ('已保存 · ' + s.ai_key) : 'sk-omni-...';
  $('#cfg-rh').placeholder = s.rh_set ? ('已保存 · ' + s.rh_key) : 'RH 控制台 → APIKEY';
  if (s.avatar) $('#cfg-avatar').value = s.avatar;
  $('#cfg-speed').value = s.speed || 1;
  $('#spdv').textContent = Number(s.speed || 1).toFixed(2);
  const sp = $('#cfg-speed');
  sp.style.setProperty('--p', ((sp.value - 0.7) / 0.6 * 100) + '%');
  $('#cfg-state').textContent = (s.ai_set ? 'AI ✓ ' : 'AI ✗ ') + (s.rh_set ? 'RH ✓' : 'RH ✗');
}

async function saveSettings(silent) {
  const body = {
    voice: $('#cfg-voice').value, speed: Number($('#cfg-speed').value),
    motion: $('#cfg-motion').value, avatar: $('#cfg-avatar').value.trim(),
  };
  const ai = $('#cfg-ai').value.trim(), rh = $('#cfg-rh').value.trim();
  if (ai) body.ai_key = ai;
  if (rh) body.rh_key = rh;
  const r = await api('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (r.error) return toast(r.error, true);
  $('#cfg-ai').value = ''; $('#cfg-rh').value = '';
  await loadSettings();
  if (!silent) toast('设置已保存到本地');
  return r;
}
function play(url) {
  localStorage.removeItem('wb_stage_cleared');
  const v = $('#player');
  v.src = url; v.load();
  $('#stage-empty').style.display = 'none';
  v.play().catch(() => {});
  setStageRatio(S.ratio);
}

async function loadLatest() {
  const d = await api('/api/latest');
  if (!d.url) return false;
  const v = $('#player');
  if (d.poster) v.poster = d.poster;
  v.src = d.url; v.load();
  $('#stage-empty').style.display = 'none';
  return true;
}

/* ---------- 舞台比例 ---------- */
function setStageRatio(r) {
  const stage = $('#stage');
  const h = stage.parentElement.clientHeight - 24;
  const [w, hh] = r.split(':').map(Number);
  const width = Math.min(stage.parentElement.clientWidth - 24, h * w / hh);
  stage.style.height = h + 'px';
  stage.style.width = Math.round(width) + 'px';
}
window.addEventListener('resize', () => setStageRatio(S.ratio));

/* ---------- 预演 ---------- */
async function plan() {
  if (!S.sel || S.selKind !== 'script') return toast('先在左边选一条文案', true);
  S.assets = await api('/api/assets');
  const q = `/api/plan?id=${S.sel}&max=${$('#max').value}` + ($('#srt').value ? '&srt=' + encodeURIComponent($('#srt').value) : '');
  const d = await api(q);
  if (d.error) return toast(d.error, true);
  S.edl = d.edl || [];
  $('#tl-meta').textContent = `${d.items} 句 · ${S.edl.length} 处插播`;
  $('#tl-track').innerHTML = S.edl.length ? S.edl.map((r, i) => {
    const a = S.assets.find(x => x.id === r.asset_id);
    const img = a ? a.url : '';
    return `<div class="tl-item" style="--i:${i}" data-t="${r.t0}">
      <img src="${img}" alt=""><div class="cap">${r.t0.toFixed(1)}s ${r.mode}</div></div>`;
  }).join('') : '<div class="tl-idle">没有命中素材</div>';
  toast('匹配 ' + S.edl.length + ' 处');
}

/* ---------- 事件 ---------- */
function syncTabs() {
  $$('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === S.tab));
  const f = $('#filters');
  const opts = S.tab === 'scripts'
    ? [['', '全部'], ['source', '原片'], ['rewrite', '二创']]
    : [['', '全部'], ['image', '图片'], ['clip', '视频']];
  f.innerHTML = opts.map(([v, n]) =>
    `<button class="chip ${S.kind === v ? 'on' : ''}" data-kind="${v}">${n}</button>`).join('');
}

$('#list').addEventListener('click', async e => {
  const c = e.target.closest('.card');
  if (!c) return;
  if (e.target.closest('.del')) {
    e.stopPropagation();
    const kind = c.dataset.kind, id = +c.dataset.id;
    const msg = kind === 'script' ? `删除文案 #${id}？` : `删除素材 #${id}（文件一并删掉）？`;
    if (!confirm(msg)) return;
    const r = await api(`/api/${kind}/${id}`, { method: 'DELETE' });
    if (r.error) return toast(r.error, true);
    if (S.sel === id && S.selKind === kind) {
      S.sel = null; S.selKind = null;
      $('#cur-id').textContent = '未选'; $('#cur-text').textContent = '已删除，重新选一条。';
    }
    toast('已删除');
    loadStats(); loadList();
    return;
  }
  select(+c.dataset.id, c.dataset.kind);
});
$('#filters').addEventListener('click', e => {
  const b = e.target.closest('.chip');
  if (!b) return;
  S.kind = b.dataset.kind; syncTabs(); loadList();
});
$$('.tab').forEach(t => t.onclick = () => { S.tab = t.dataset.tab; S.kind = ''; syncTabs(); loadList(); });

$('#btn-ingest').onclick = () => {
  const url = $('#url').value.trim();
  if (!url) return toast('先粘一条链接', true);
  runJob('/api/ingest', { url }, '解析入库');
};
$('#btn-rewrite').onclick = () => {
  if (!S.sel || S.selKind !== 'script') return toast('先选一条文案', true);
  runJob('/api/rewrite', { id: S.sel, n: 3, chars: Math.max(300, (S.cur?.text || '').length) }, '二创');
};
$('#btn-copy').onclick = () => copy(S.cur?.text || '');
$('#btn-plan').onclick = plan;
$('#btn-render').onclick = () => {
  if (!S.sel || S.selKind !== 'script') return toast('先选一条文案', true);
  runJob('/api/render', {
    id: S.sel, ratio: S.ratio, quality: S.quality,
    main: $('#main').value.trim(), srt: $('#srt').value.trim(),
    max: +$('#max').value,
  }, '出片 ' + S.ratio + ' ' + S.quality);
};
$('#btn-matrix').onclick = () => {
  if (!S.sel || S.selKind !== 'script') return toast('先选一条文案', true);
  runJob('/api/matrix', {
    id: S.sel, main: $('#main').value.trim(), srt: $('#srt').value.trim(), max: +$('#max').value,
  }, '六联导出');
};
$$('#seg-ratio button').forEach(b => b.onclick = () => {
  $$('#seg-ratio button').forEach(x => x.classList.remove('on'));
  b.classList.add('on'); S.ratio = b.dataset.ratio; setStageRatio(S.ratio);
});
$$('#seg-quality button').forEach(b => b.onclick = () => {
  $$('#seg-quality button').forEach(x => x.classList.remove('on'));
  b.classList.add('on'); S.quality = b.dataset.quality;
});
$('#max').oninput = e => {
  $('#maxv').textContent = e.target.value;
  e.target.style.setProperty('--p', (e.target.value / 24 * 100) + '%');
};
$('#modal').onclick = e => { if (e.target.id === 'modal') $('#modal').classList.remove('on'); };
document.addEventListener('keydown', e => { if (e.key === 'Escape') $('#modal').classList.remove('on'); });

/* ---------- 设置事件 ---------- */
$('#cfg-speed').oninput = e => {
  $('#spdv').textContent = Number(e.target.value).toFixed(2);
  e.target.style.setProperty('--p', ((e.target.value - 0.7) / 0.6 * 100) + '%');
};
$('#btn-save').onclick = () => saveSettings(false);
$('#btn-test').onclick = async () => {
  await saveSettings(true);
  toast('测试连接中…');
  const r = await api('/api/settings/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  const line = [
    'AI 站: ' + (r.ai?.ok ? '✓ 可用' : '✗ ' + (r.ai?.error || '失败')),
    'RunningHub: ' + (r.rh?.ok ? ('✓ 可用 · 积分 ' + (r.rh.point ?? '-')) : '✗ ' + (r.rh?.error || '失败')),
  ].join('\n');
  log('== 连接测试 ==\n' + line);
  toast(r.ai?.ok && r.rh?.ok ? '两个 key 都通' : '有 key 不通，看右侧日志', !(r.ai?.ok && r.rh?.ok));
};
$('#btn-avatar').onclick = () => $('#cfg-avatar-file').click();
$('#cfg-avatar-file').onchange = e => {
  const f = e.target.files && e.target.files[0];
  if (!f) return;
  const fr = new FileReader();
  fr.onload = async () => {
    const r = await api('/api/avatar', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: f.name, data: fr.result }) });
    if (r.error) return toast(r.error, true);
    $('#cfg-avatar').value = r.path;
    toast('形象图已保存');
  };
  fr.readAsDataURL(f);
};
async function produce() {
  if (!S.sel || S.selKind !== 'script') return toast('先在左边选一条文案', true);
  await saveSettings(true);
  runJob('/api/produce', { id: S.sel, ratio: S.ratio, quality: S.quality, max: +$('#max').value },
    '配音 + 数字人 + 出片');
}
$('#btn-produce').onclick = produce;
$('#btn-produce-top').onclick = produce;

/* 清空中间舞台 */
$('#btn-clear').onclick = () => {
  const v = $('#player');
  v.pause();
  v.removeAttribute('src');
  v.removeAttribute('poster');
  v.load();
  $('#stage-empty').style.display = '';
  localStorage.setItem('wb_stage_cleared', '1');
  toast('已清空舞台演示');
};

/* 试听音色 */
$('#btn-preview').onclick = async () => {
  const btn = $('#btn-preview');
  if (btn.disabled) return;
  btn.disabled = true; btn.textContent = '生成中…';
  try {
    const r = await api('/api/tts_preview', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: $('#preview-text').value.trim(),
        voice: $('#cfg-voice').value, speed: Number($('#cfg-speed').value),
      }),
    });
    if (r.error) { toast(r.error, true); return; }
    const au = $('#preview-audio');
    au.style.display = 'block';
    au.src = r.url + '?t=' + Date.now();
    au.play().catch(() => {});
    toast('试听 ' + (r.duration || 0) + 's');
  } finally {
    btn.disabled = false; btn.textContent = '试听音色';
  }
};

/* 克隆音色：授权声明必须用户本人勾选 */
let cloneFile = null;
$('#btn-clone').onclick = () => {
  const b = $('#clonebox');
  b.style.display = b.style.display === 'none' ? 'flex' : 'none';
};
$('#btn-clone-file').onclick = () => $('#clone-file').click();
$('#clone-file').onchange = e => {
  cloneFile = (e.target.files && e.target.files[0]) || null;
  $('#clone-file-name').textContent = cloneFile ? cloneFile.name : '未选文件';
};
$('#btn-clone-go').onclick = () => {
  if (!cloneFile) return toast('先选一段参考音频（5~30 秒清晰人声）', true);
  if (!$('#clone-consent').checked) return toast('请先勾选授权确认（必须你本人确认）', true);
  const name = $('#clone-name').value.trim() || '我的音色';
  const fr = new FileReader();
  fr.onload = () => runJob('/api/voice_clone', {
    name, filename: cloneFile.name, data: fr.result, consent: true,
  }, '克隆音色');
  fr.readAsDataURL(cloneFile);
};

/* ---------- 启动 ---------- */
(async function boot() {
  const qs = new URLSearchParams(location.search);
  if (qs.get('tab') === 'assets') { S.tab = 'assets'; S.kind = ''; }
  syncTabs();
  await loadStats();
  await loadList();
  setStageRatio(S.ratio);
  $('#max').dispatchEvent(new Event('input'));
  await loadSettings();
  if (!localStorage.getItem('wb_stage_cleared')) await loadLatest();
  if (qs.get('tab') !== 'assets' && S.scripts.length) {
    await select(S.scripts[0].id, 'script');
    try { await plan(); } catch (e) { /* 静默 */ }
  }
})();
