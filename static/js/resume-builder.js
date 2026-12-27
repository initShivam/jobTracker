(() => {
  const form = document.getElementById('resume-wizard');
  if (!form) return;
  let data = {};
  try { data = JSON.parse(document.getElementById('resume-initial-data').textContent || '{}'); } catch { data = {}; }
  const steps = [...form.querySelectorAll('.rb-step')];
  const repeatSpecs = {
    education: [['institution', 'School / University'], ['degree', 'Degree'], ['field', 'Field of study'], ['start_date', 'Start date'], ['end_date', 'End date'], ['details', 'Relevant details']],
    experiences: [['company', 'Employer'], ['role', 'Job title'], ['location', 'Location'], ['start_date', 'Start date'], ['end_date', 'End date'], ['bullets', 'Responsibilities and achievements (one per line)', 'textarea']],
    internships: [['company', 'Organization'], ['role', 'Internship title'], ['location', 'Location'], ['start_date', 'Start date'], ['end_date', 'End date'], ['bullets', 'Responsibilities and achievements (one per line)', 'textarea']],
    projects: [['name', 'Project name'], ['technologies', 'Technologies'], ['description', 'Project description', 'textarea']]
  };
  let current = 0;
  const esc = (s) => String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const field = (key, label, type = 'text', value = '') => `<label class="rb-field">${label}<input data-entry-field="${key}" type="${type}" value="${esc(value)}"></label>`;

  function addEntry(section, entry = {}) {
    const list = form.querySelector(`[data-repeat="${section}"]`);
    const card = document.createElement('div'); card.className = 'rb-entry-card';
    card.innerHTML = `<div class="rb-entry-heading"><b>${section === 'experiences' ? 'Experience' : section === 'internships' ? 'Internship' : section === 'education' ? 'Education' : 'Project'}</b><div><button type="button" class="rb-order" aria-label="Move entry up">↑</button><button type="button" class="rb-order" aria-label="Move entry down">↓</button><button type="button" class="rb-remove-entry">Remove</button></div></div><div class="rb-field-grid">${repeatSpecs[section].map(([key,label,type]) => type === 'textarea' ? `<label class="rb-field rb-field-wide">${label}<textarea data-entry-field="${key}" rows="3">${esc(entry[key])}</textarea></label>` : field(key,label, 'text', entry[key])).join('')}</div>${form.dataset.aiUrl && (section === 'experiences' || section === 'internships' || section === 'projects') ? `<button type="button" class="rb-entry-ai">✦ Improve wording with AI</button><div class="rb-entry-proposal" hidden><b>Suggested wording</b><p></p><button type="button" class="rb-button rb-entry-accept">Use suggestion</button><button type="button" class="rb-text-button rb-entry-dismiss">Keep original</button></div>` : ''}`;
    card.querySelector('.rb-remove-entry').onclick = () => { card.remove(); update(); };
    const [up,down] = card.querySelectorAll('.rb-order');
    up.onclick = () => { if (card.previousElementSibling) list.insertBefore(card, card.previousElementSibling); update(); };
    down.onclick = () => { if (card.nextElementSibling) list.insertBefore(card.nextElementSibling, card); update(); };
    const ai = card.querySelector('.rb-entry-ai');
    if (ai) ai.onclick = async () => {
      const status = card.querySelector('.rb-entry-proposal'), output = status.querySelector('p'), target = card.querySelector('[data-entry-field="bullets"], [data-entry-field="description"]');
      ai.disabled = true; ai.textContent = 'Preparing suggestion…';
      try {
        const response = await fetch(form.dataset.aiUrl, {method:'POST', headers:{'Content-Type':'application/json','X-CSRFToken':form.querySelector('[name=csrfmiddlewaretoken]').value}, body:JSON.stringify({section:section === 'projects' ? 'project' : 'experience', facts:{...read(), selected_content:target.value}})});
        const result = await response.json(); if (!response.ok) throw new Error(result.error || 'Suggestion unavailable.');
        output.textContent = result.suggestion || 'No change suggested.'; status.hidden = false;
        card.querySelector('.rb-entry-accept').onclick = () => { target.value = result.suggestion; status.hidden = true; update(); };
        card.querySelector('.rb-entry-dismiss').onclick = () => { status.hidden = true; };
      } catch (error) { ai.textContent = error.message; }
      finally { ai.disabled = false; if (!card.querySelector('.rb-entry-proposal:not([hidden])')) ai.textContent = '✦ Improve wording with AI'; }
    };
    card.addEventListener('input', update); list.append(card);
  }
  function read() {
    const personal = {}; form.querySelectorAll('[data-personal]').forEach(el => personal[el.dataset.personal] = el.value.trim());
    const result = {...data, personal};
    form.querySelectorAll('[data-repeat]').forEach(list => { const key = list.dataset.repeat; result[key] = [...list.querySelectorAll('.rb-entry-card')].map(card => { const obj = {}; card.querySelectorAll('[data-entry-field]').forEach(el => obj[el.dataset.entryField] = el.value.trim()); return obj; }).filter(obj => Object.values(obj).some(Boolean)); });
    form.querySelectorAll('[data-list]').forEach(el => result[el.dataset.list] = el.value.split(/[\n,]/).map(x => x.trim()).filter(Boolean));
    const summary = form.querySelector('[data-value="summary"]'); result.summary = summary.value.trim();
    return result;
  }
  function updatePreview() {
    const d = read(), p = d.personal || {}, preview = document.getElementById('rb-live-preview');
    document.getElementById('rb-preview-title').textContent = form.elements.title.value || 'My Resume';
    preview.querySelector('.rb-paper-name').textContent = p.name || 'Your name';
    preview.querySelector('.rb-paper-contact').textContent = [p.email,p.phone,p.location].filter(Boolean).join(' · ');
    const blocks = [];
    if (p.headline) blocks.push(`<h2>${esc(p.headline)}</h2>`);
    if (d.summary) blocks.push(`<h3>Professional Summary</h3><p>${esc(d.summary)}</p>`);
    const sections = [['experiences','Experience'],['internships','Internships'],['education','Education'],['projects','Projects']];
    sections.forEach(([key,label]) => { (d[key] || []).forEach(e => { const heading = e.role || e.degree || e.name || label; const sub = e.company || e.institution || e.technologies || ''; const dates = [e.start_date,e.end_date].filter(Boolean).join(' – '); blocks.push(`<h3>${esc(label)}</h3><b>${esc(heading)}</b><span class="rb-preview-sub">${esc(sub)} ${esc(dates)}</span>${e.description ? `<p>${esc(e.description)}</p>` : ''}${e.details ? `<p>${esc(e.details)}</p>` : ''}${e.bullets ? `<ul>${esc(e.bullets).split('\n').filter(Boolean).map(b=>`<li>${b}</li>`).join('')}</ul>` : ''}`); }); });
    if ((d.skills || []).length) blocks.push(`<h3>Skills</h3><p>${esc(d.skills.join(' · '))}</p>`);
    [['certifications','Certifications'],['achievements','Achievements'],['coursework','Relevant Coursework'],['languages','Languages']].forEach(([key,label]) => { if ((d[key] || []).length) blocks.push(`<h3>${label}</h3><p>${esc(d[key].join(' · '))}</p>`); });
    preview.querySelector('.rb-paper-body').innerHTML = blocks.join('') || '<p>Start adding details to preview your resume.</p>';
    preview.className = `rb-live-paper rb-template-${form.querySelector('[name="template"]:checked')?.value || 'ats_classic'}`;
    document.getElementById('rb-review-summary').innerHTML = `<p><b>${esc(p.name || 'Name not added')}</b> · ${esc(form.elements.target_role.value || 'Target role not set')}</p><p>${Object.values(d).filter(Array.isArray).reduce((n,a)=>n+a.length,0)} entries and ${d.skills?.length || 0} skills added.</p>`;
  }
  function hydrate() {
    const p = data.personal || {};
    form.querySelectorAll('[data-personal]').forEach(el => el.value = p[el.dataset.personal] || '');
    Object.keys(repeatSpecs).forEach(key => (Array.isArray(data[key]) ? data[key] : []).forEach(entry => addEntry(key, entry)));
    form.querySelectorAll('[data-list]').forEach(el => el.value = (data[el.dataset.list] || []).join('\n'));
    form.querySelector('[data-value="summary"]').value = typeof data.summary === 'string' ? data.summary : '';
  }
  function show(index) {
    current = Math.max(0, Math.min(steps.length - 1, index));
    steps.forEach((step,i) => step.classList.toggle('is-active', i === current));
    const labels = ['Choose template','Personal information','Education','Experience & internships','Skills & projects','Professional summary','Additional sections','Review & preview'];
    document.getElementById('rb-step-title').textContent = labels[current];
    document.getElementById('rb-step-number').textContent = current + 1;
    document.getElementById('rb-progress-fill').style.width = `${((current+1)/steps.length)*100}%`;
    document.getElementById('rb-back').disabled = current === 0;
    document.getElementById('rb-next').hidden = current === steps.length - 1;
    document.getElementById('rb-skip').hidden = current === 0 || current === steps.length - 1;
    document.getElementById('rb-save').hidden = current !== steps.length - 1;
    if (current === steps.length - 1) updatePreview();
  }
  form.querySelectorAll('[data-add]').forEach(btn => btn.onclick = () => { addEntry(btn.dataset.add); update(); });
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  function update() { data = read(); updatePreview(); }
  document.getElementById('rb-next').onclick = () => {
    const error = document.getElementById('rb-form-error'); error.textContent = '';
    if (current === 1 && !form.querySelector('[data-personal="name"]').value.trim()) { error.textContent = 'Please add your name before continuing.'; form.querySelector('[data-personal="name"]').focus(); return; }
    show(current + 1);
  };
  document.getElementById('rb-skip').onclick = () => show(current + 1);
  document.getElementById('rb-back').onclick = () => show(current - 1);
  form.addEventListener('submit', e => {
    const p = read().personal || {};
    if (!p.name) { e.preventDefault(); show(1); document.getElementById('rb-form-error').textContent = 'Please add your name before saving.'; return; }
    document.getElementById('resume-data').value = JSON.stringify(read());
  });
  form.querySelectorAll('[name="template"]').forEach(el => el.addEventListener('change', update));
  const aiButton = document.getElementById('rb-ai-summary');
  if (aiButton) aiButton.addEventListener('click', async () => {
    const status = document.getElementById('rb-ai-status'), proposal = document.getElementById('rb-ai-proposal');
    status.textContent = 'Getting a factual wording suggestion…'; aiButton.disabled = true; proposal.hidden = true;
    try {
      const response = await fetch(aiButton.dataset.url, {method:'POST', headers:{'Content-Type':'application/json','X-CSRFToken':form.querySelector('[name=csrfmiddlewaretoken]').value}, body:JSON.stringify({section:'summary', facts:read()})});
      const result = await response.json(); if (!response.ok) throw new Error(result.error || 'Suggestion unavailable.');
      document.getElementById('rb-ai-proposal-text').textContent = result.suggestion || 'No wording change was suggested.';
      document.getElementById('rb-ai-questions').innerHTML = (result.questions || []).map(q => `<li>${esc(q)}</li>`).join('');
      proposal.hidden = false; status.textContent = '';
      document.getElementById('rb-ai-apply').onclick = () => { form.querySelector('[data-value="summary"]').value = result.suggestion; proposal.hidden = true; update(); };
      document.getElementById('rb-ai-dismiss').onclick = () => { proposal.hidden = true; };
    } catch (error) { status.textContent = error.message; } finally { aiButton.disabled = false; }
  });
  hydrate(); update(); show(0);
  if (location.hash === '#resume-editor') document.getElementById('resume-editor').scrollIntoView({behavior:'smooth'});
})();
