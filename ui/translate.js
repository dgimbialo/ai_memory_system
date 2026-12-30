/**
 * translate.js - entry texts in the language of the page.
 * The AI agent on this computer translates an entry once, the server keeps the result.
 */
import { API } from './app.js';
import { t, getLanguage } from './translations.js';

let known = new Map();             // entry id -> translated fields
const errors = new Map(), running = new Map();
let original = localStorage.getItem('showOriginal') === '1';

const wanted = () => getLanguage() !== 'en';
export const isOn = () => wanted() && !original;

/** The entry as it is shown: with the translated texts when there are any. */
export const local = e => (e && isOn() && known.has(e.id) ? { ...e, ...known.get(e.id) } : e);

/** What to say about the text of an entry; null = nothing. */
export function translationState(id) {
  const k = known.get(id);
  if (!wanted() || k?.same) return null;
  if (original) return { name: 'original' };
  if (k?.complete) return { name: 'done' };
  return errors.has(id) ? { name: 'failed', error: errors.get(id) } : { name: 'busy' };
}

/** The translations made before, for lists and titles. */
export async function loadTranslations() {
  known = new Map(wanted() && API.hasProject() ? Object.entries(await API.get('translations', { lang: getLanguage() })) : []);
  errors.clear();
}

/** Ask for one entry. Resolves when it is ready or failed; true = something changed. */
export async function translateEntry(id) {
  if (!isOn() || known.get(id)?.complete || errors.has(id)) return false;
  if (!running.has(id)) {
    running.set(id, API.post('translate', { ids: [id], lang: getLanguage() })
      .then(got => { known.set(id, got[id] || { complete: true, same: true }); })
      .catch(err => errors.set(id, err.message === 'no_agent' ? t('tr.noAgent') : `${t('tr.failed')}: ${err.message}`))
      .finally(() => running.delete(id)));
  }
  await running.get(id);
  return true;
}

/** A click on a button of the note: true when it was one. */
export function translationClick(button, id) {
  const what = button?.dataset.tr;
  if (!what) return false;
  if (what === 'retry') errors.delete(id);
  else { original = what === 'original'; localStorage.setItem('showOriginal', original ? '1' : '0'); }
  return true;
}
