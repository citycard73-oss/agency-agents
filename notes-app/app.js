const STORAGE_KEY = 'simple-notes-v1';

const noteForm = document.querySelector('#note-form');
const titleInput = document.querySelector('#note-title');
const contentInput = document.querySelector('#note-content');
const submitBtn = document.querySelector('#submit-btn');
const resetBtn = document.querySelector('#reset-btn');
const searchInput = document.querySelector('#search-input');
const clearAllBtn = document.querySelector('#clear-all-btn');
const notesList = document.querySelector('#notes-list');
const noteTemplate = document.querySelector('#note-template');
const emptyState = document.querySelector('#empty-state');

let notes = loadNotes();
let editingNoteId = null;

renderNotes();

noteForm.addEventListener('submit', (event) => {
  event.preventDefault();

  const title = titleInput.value.trim();
  const content = contentInput.value.trim();

  if (!title || !content) return;

  if (editingNoteId) {
    notes = notes.map((note) =>
      note.id === editingNoteId
        ? {
            ...note,
            title,
            content,
            updatedAt: new Date().toISOString(),
          }
        : note,
    );
  } else {
    notes.unshift({
      id: crypto.randomUUID(),
      title,
      content,
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
    });
  }

  persist();
  resetForm();
  renderNotes(searchInput.value.trim());
});

resetBtn.addEventListener('click', () => {
  resetForm();
});

searchInput.addEventListener('input', () => {
  renderNotes(searchInput.value.trim());
});

clearAllBtn.addEventListener('click', () => {
  if (!notes.length) return;

  const confirmed = window.confirm('Удалить все заметки? Это действие нельзя отменить.');
  if (!confirmed) return;

  notes = [];
  persist();
  resetForm();
  renderNotes();
});

notesList.addEventListener('click', (event) => {
  const target = event.target;
  if (!(target instanceof HTMLButtonElement)) return;

  const action = target.dataset.action;
  const item = target.closest('.note-item');
  if (!item) return;

  const noteId = item.dataset.id;
  const note = notes.find((entry) => entry.id === noteId);
  if (!note) return;

  if (action === 'delete') {
    notes = notes.filter((entry) => entry.id !== noteId);
    persist();

    if (editingNoteId === noteId) {
      resetForm();
    }

    renderNotes(searchInput.value.trim());
  }

  if (action === 'edit') {
    editingNoteId = noteId;
    titleInput.value = note.title;
    contentInput.value = note.content;
    submitBtn.textContent = 'Сохранить изменения';
    titleInput.focus();
  }
});

function renderNotes(query = '') {
  notesList.innerHTML = '';

  const normalizedQuery = query.toLowerCase();
  const filtered = notes.filter(({ title, content }) => {
    if (!normalizedQuery) return true;
    return (
      title.toLowerCase().includes(normalizedQuery) ||
      content.toLowerCase().includes(normalizedQuery)
    );
  });

  filtered.forEach((note) => {
    const clone = noteTemplate.content.firstElementChild.cloneNode(true);
    clone.dataset.id = note.id;
    clone.querySelector('.note-item__title').textContent = note.title;
    clone.querySelector('.note-item__content').textContent = note.content;
    clone.querySelector('.note-item__meta').textContent = `Обновлено: ${formatDate(note.updatedAt)}`;
    notesList.appendChild(clone);
  });

  emptyState.hidden = filtered.length > 0;
}

function loadNotes() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed;
  } catch {
    return [];
  }
}

function persist() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(notes));
}

function resetForm() {
  editingNoteId = null;
  noteForm.reset();
  submitBtn.textContent = 'Добавить заметку';
}

function formatDate(value) {
  return new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(value));
}
