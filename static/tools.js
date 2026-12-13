const form = document.querySelector('#tool-search-form');
const queryInput = document.querySelector('#tool-query');
const categoriesContainer = document.querySelector('#tool-categories');
const statusText = document.querySelector('#tool-status');
const countText = document.querySelector('#tool-count');
const toolGrid = document.querySelector('#tool-grid');
let activeCategory = 'All tools';
let requestController;
const soundToggle = document.querySelector('#tool-sound-toggle');
const soundStorageKey = 'ai-tool-card-hover-sound';
let soundEnabled = true;
let audioContext;
let lastHoverSound = 0;

try {
  const savedSoundSetting = localStorage.getItem(soundStorageKey);
  if (savedSoundSetting !== null) soundEnabled = savedSoundSetting === 'on';
} catch (_) {
  // Keep the default setting if browser storage is unavailable.
}

function updateSoundToggle() {
  if (!soundToggle) return;
  soundToggle.setAttribute('aria-pressed', String(soundEnabled));
  soundToggle.textContent = `Hover sound: ${soundEnabled ? 'On' : 'Off'}`;
}

function getAudioContext() {
  if (!audioContext) {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    try {
      if (AudioContextClass) audioContext = new AudioContextClass();
    } catch (_) {
      return null;
    }
  }
  if (audioContext?.state === 'suspended') audioContext.resume().catch(() => {});
  return audioContext;
}

function playCardHoverSound() {
  if (!soundEnabled) return;
  const now = performance.now();
  if (now - lastHoverSound < 90) return;
  lastHoverSound = now;
  const context = getAudioContext();
  if (!context) return;

  const start = context.currentTime;
  const oscillator = context.createOscillator();
  const volume = context.createGain();
  oscillator.type = 'sine';
  oscillator.frequency.setValueAtTime(620, start);
  oscillator.frequency.exponentialRampToValueAtTime(820, start + 0.045);
  volume.gain.setValueAtTime(0.0001, start);
  volume.gain.exponentialRampToValueAtTime(0.018, start + 0.008);
  volume.gain.exponentialRampToValueAtTime(0.0001, start + 0.065);
  oscillator.connect(volume);
  volume.connect(context.destination);
  oscillator.start(start);
  oscillator.stop(start + 0.07);
}

soundToggle?.addEventListener('click', () => {
  soundEnabled = !soundEnabled;
  updateSoundToggle();
  if (soundEnabled) getAudioContext();
  try {
    localStorage.setItem(soundStorageKey, soundEnabled ? 'on' : 'off');
  } catch (_) {
    // The sound toggle still works for this page if storage is unavailable.
  }
});
updateSoundToggle();

document.addEventListener('pointerdown', () => {
  if (soundEnabled) getAudioContext();
}, { once: true });

toolGrid.addEventListener('pointerover', (event) => {
  if (event.pointerType !== 'mouse') return;
  const card = event.target.closest('.tool-card');
  if (!card || card.contains(event.relatedTarget)) return;
  playCardHoverSound();
});

function makeToolCard(tool, index) {
  const card = document.createElement('article');
  card.className = 'tool-card';
  card.style.setProperty('--card-order', index);

  const top = document.createElement('div');
  top.className = 'tool-card-top';
  const icon = document.createElement('span');
  icon.className = 'tool-icon';
  icon.setAttribute('aria-hidden', 'true');
  icon.textContent = tool.icon;
  const category = document.createElement('span');
  category.className = 'tool-category';
  category.textContent = tool.category;
  top.append(icon, category);

  const title = document.createElement('h3');
  title.textContent = tool.name;
  const publisher = document.createElement('p');
  publisher.className = 'tool-publisher';
  publisher.textContent = tool.publisher;
  const description = document.createElement('p');
  description.className = 'tool-description';
  description.textContent = tool.description;

  const link = document.createElement('a');
  link.className = 'tool-open';
  link.href = tool.website;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.textContent = 'Visit tool';
  link.setAttribute('aria-label', `Visit ${tool.name}, opens in a new tab`);
  const arrow = document.createElement('span');
  arrow.setAttribute('aria-hidden', 'true');
  arrow.textContent = '↗';
  link.append(arrow);

  const actions = document.createElement('div');
  actions.className = 'tool-card-actions';
  const comments = document.createElement('a');
  comments.className = 'tool-comments-link';
  comments.href = `/tools/${encodeURIComponent(tool.slug)}/comments`;
  comments.textContent = `Comments · ${tool.comment_count}`;
  actions.append(comments, link);

  card.append(top, title, publisher, description, actions);
  return card;
}

function renderCategories(categories) {
  categoriesContainer.replaceChildren();
  categories.forEach((category) => {
    const button = document.createElement('button');
    button.className = 'category-chip';
    button.type = 'button';
    button.textContent = category;
    button.setAttribute('aria-pressed', String(category === activeCategory));
    button.addEventListener('click', () => {
      activeCategory = category;
      categoriesContainer.querySelectorAll('button').forEach((chip) => {
        chip.setAttribute('aria-pressed', String(chip === button));
      });
      loadTools();
    });
    categoriesContainer.append(button);
  });
}

async function loadTools() {
  requestController?.abort();
  requestController = new AbortController();
  statusText.textContent = 'Finding tools…';
  const params = new URLSearchParams({ q: queryInput.value.trim(), category: activeCategory });
  try {
    const response = await fetch(`/api/tools?${params}`, {
      signal: requestController.signal,
      headers: { Accept: 'application/json' },
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not load AI tools.');
    renderCategories(data.categories);
    toolGrid.replaceChildren(...data.results.map(makeToolCard));
    countText.textContent = `${data.results.length} ${data.results.length === 1 ? 'tool' : 'tools'}`;
    statusText.textContent = data.results.length
      ? `${data.results.length} ${data.results.length === 1 ? 'tool' : 'tools'} to explore`
      : 'No tools match that search. Try another phrase or category.';
  } catch (error) {
    if (error.name !== 'AbortError') {
      toolGrid.replaceChildren();
      countText.textContent = 'Directory unavailable';
      statusText.textContent = error.message;
    }
  }
}

form.addEventListener('submit', (event) => {
  event.preventDefault();
  loadTools();
  document.querySelector('#tools').scrollIntoView({ behavior: 'smooth', block: 'start' });
});

queryInput.addEventListener('input', () => {
  window.clearTimeout(queryInput.searchTimer);
  queryInput.searchTimer = window.setTimeout(loadTools, 180);
});

loadTools();
