(() => {
  const byId = id => document.getElementById(id);
  const generator = byId('generator');
  const generate = byId('generate');
  const reset = document.querySelector('.try-meter time');
  if (reset) {
    const date = new Date(reset.dateTime);
    reset.textContent = date.toLocaleTimeString(undefined, {
      hour: 'numeric', minute: '2-digit', timeZoneName: 'short'
    });
    if (!generate) {
      // Let a user start a new brief after reset without discarding their last cards.
      setTimeout(() => {
        const offer = document.querySelector('.upgrade');
        const link = document.createElement('a');
        link.href = location.pathname;
        link.textContent = 'Start a new generation →';
        document.querySelector('.try-meter').textContent = 'Daily tries refreshed.';
        offer.replaceChildren(link);
      }, Math.max(0, date.getTime() - Date.now()));
    }
  }
  const initial = generate?.textContent;
  generator?.addEventListener('submit', () => {
    generate.disabled = true;
    generate.textContent = 'Creating five prompts…';
  });
  window.addEventListener('pageshow', () => {
    if (!generate) return;
    generate.disabled = false;
    generate.textContent = initial;
  });
  document.querySelectorAll('.examples button').forEach(button => {
    button.onclick = () => {
      byId('idea').value = button.querySelector('span').textContent;
      byId('idea').focus();
    };
  });

  const form = byId('results');
  if (!byId('destination')) return;
  const folder = byId('folder');
  const name = byId('folder-name');
  const feedback = byId('feedback');
  const save = byId('save');
  const all = byId('all');
  const cards = Array.from(form.querySelectorAll('.variant'), node => ({
    node, title: node.querySelector('h3').textContent,
    check: node.querySelector('input'), editor: node.querySelector('textarea'),
    edit: node.querySelector('.edit'), remove: node.querySelector('.remove'),
    link: node.querySelector('a'), message: node.querySelector('small'), saved: null
  }));
  const selected = () => cards.filter(c => !c.saved && c.check.checked);
  let busy = false;

  function refresh() {
    const count = selected().length;
    const available = cards.filter(c => !c.saved).length;
    const option = folder.selectedOptions[0];
    byId('jump').textContent = 'Save selected (' + count + ') ↓';
    byId('name-wrap').hidden = folder.value !== 'new';
    name.required = folder.value === 'new';
    byId('visibility').hidden = option?.dataset.public !== '1';
    all.textContent = count === available ? 'Clear selection' : 'Select all';
    all.disabled = busy || !available;
    save.textContent = count ? 'Add ' + count + (count === 1 ? ' prompt' : ' prompts') + ' to project' : 'Add to project';
    save.disabled = busy || !count;
    folder.disabled = name.disabled = busy;
    if (generate) generate.disabled = busy;
    for (const card of cards) {
      card.check.disabled = card.edit.disabled = busy || !!card.saved;
      card.remove.disabled = busy;
      card.editor.readOnly = busy || !!card.saved;
    }
  }

  function updateSpaces(option, left) {
    option.dataset.left = left;
    option.textContent = option.dataset.label + ' · ' + (left ? left + ' spaces left' : 'Full');
    option.disabled = !left;
    if (!left && option.selected) folder.value = '';
  }
  for (const option of folder.options) {
    option.dataset.label = option.textContent.replace(/ · (Full|\d+ spaces left)$/, '');
  }

  async function post(url, fields = {}) {
    const response = await fetch(url, {
      method: 'POST', headers: {Accept: 'application/json'},
      body: new URLSearchParams({...fields, csrf_token: form.elements.csrf_token.value})
    });
    if (!response.headers.get('content-type')?.includes('application/json')) {
      throw new Error('Reload the page and sign in again.');
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Please try again.');
    return data;
  }

  function showEditor(card) {
    card.node.querySelector('.preview').hidden = true;
    card.editor.hidden = false;
    card.edit.hidden = true;
    card.editor.focus();
  }

  for (const card of cards) {
    card.edit.onclick = () => showEditor(card);
    card.check.onchange = () => { feedback.textContent = ''; refresh(); };
    card.node.querySelector('.copy').onclick = async () => {
      try {
        await navigator.clipboard.writeText(card.editor.value);
        card.message.textContent = 'Copied to clipboard.';
      } catch {
        showEditor(card);
        card.editor.select();
        card.message.textContent = 'Press Ctrl+C or ⌘C to copy.';
      }
    };
    card.remove.onclick = async () => {
      const {option, delete_url} = card.saved;
      if (!confirm('Delete “' + card.title + '” from ' + option.dataset.label + '?')) return;
      busy = true;
      refresh();
      try {
        await post(delete_url);
        updateSpaces(option, Number(option.dataset.left) + 1);
        card.saved = null;
        card.node.classList.remove('saved');
        card.link.hidden = card.remove.hidden = true;
        card.check.parentElement.hidden = false;
        card.message.textContent = 'Removed from project.';
        feedback.textContent = '';
      } catch (error) {
        card.message.textContent = error.message;
      } finally {
        busy = false;
        refresh();
      }
    };
  }
  all.onclick = () => {
    const select = cards.some(c => !c.saved && !c.check.checked);
    cards.forEach(c => { if (!c.saved) c.check.checked = select; });
    feedback.textContent = '';
    refresh();
  };
  folder.onchange = () => { feedback.textContent = ''; refresh(); };

  form.onsubmit = async event => {
    event.preventDefault();
    const batch = selected();
    if (busy || !batch.length) return;
    let option = folder.selectedOptions[0];
    if (Number(option.dataset.left) < batch.length) {
      feedback.textContent = 'This folder has room for ' + option.dataset.left + '. Choose fewer cards or another project.';
      return;
    }
    for (const card of batch) {
      const size = Array.from(card.editor.value.trim()).length;
      if (!size || size > 1500) {
        showEditor(card);
        card.message.textContent = 'Edit this prompt to between 1 and 1,500 characters before saving.';
        return;
      }
    }
    busy = true;
    refresh();
    let added = 0;
    try {
      for (const card of batch) {
        feedback.textContent = 'Saving ' + (added + 1) + ' of ' + batch.length + '…';
        const data = await post(form.action, {
          title: card.title, prompt_text: card.editor.value,
          folder_id: option.value, folder_name: name.value
        });
        if (option.value === 'new') {
          const created = new Option(name.value.trim() + ' · Private', data.folder_id);
          created.dataset.label = created.textContent;
          created.dataset.left = option.dataset.left;
          folder.insertBefore(created, option);
          if (!data.can_create_folder) option.remove();
          option = created;
          folder.value = created.value;
          name.value = '';
        }
        card.saved = {...data, option};
        card.node.classList.add('saved');
        card.check.checked = false;
        card.check.parentElement.hidden = true;
        card.link.href = data.folder_url;
        card.link.textContent = 'View ' + option.dataset.label;
        card.remove.hidden = card.link.hidden = false;
        card.message.textContent = 'Saved.';
        updateSpaces(option, data.full ? 0 : Number(option.dataset.left) - 1);
        added++;
      }
      feedback.textContent = 'Saved ' + added + ' to ' + option.dataset.label + '.';
    } catch (error) {
      feedback.textContent = added + ' saved. ' + error.message;
    } finally {
      busy = false;
      refresh();
    }
  };
  refresh();
})();
