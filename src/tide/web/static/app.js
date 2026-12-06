const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const paths = {
  layers:'<rect x="5" y="3" width="15" height="15" rx="3"/><path d="M16 21H5a3 3 0 0 1-3-3V7"/>',
  news:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 8h4v4H7zM15 8h2M15 12h2M7 16h10"/>',
  compass:'<circle cx="12" cy="12" r="9"/><path d="m16 8-2.5 5.5L8 16l2.5-5.5Z"/>',
  chat:'<path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H4l-2 2V11.5A8.5 8.5 0 0 1 10.5 3h2a8.5 8.5 0 0 1 8.5 8.5Z"/><path d="M7 10h9M7 14h6"/>',
  bookmark:'<path d="M6 4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v17l-6-4-6 4Z"/>',
  search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  sliders:'<path d="M4 5h16M4 12h16M4 19h16"/><circle cx="9" cy="5" r="2" fill="var(--bg)"/><circle cx="16" cy="12" r="2" fill="var(--bg)"/><circle cx="8" cy="19" r="2" fill="var(--bg)"/>',
  chevron:'<path d="m9 5 7 7-7 7"/>',
  'arrow-up-right':'<path d="M6 18 18 6M6 6h12v12"/>',
  'arrow-up':'<path d="M12 20V4M5 11l7-7 7 7"/>',
  close:'<path d="m6 6 12 12M6 18 18 6"/>',
  minus:'<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
  check:'<path d="m5 12 4 4L19 6"/>'
};
function icon(name){return `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${paths[name] || paths.compass}</svg>`;}
$$('[data-icon]').forEach(el => el.innerHTML = icon(el.dataset.icon));
function escapeHTML(s){return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function safeURL(u){return typeof u==='string'&&/^https?:\/\//i.test(u)?u:'';}
function readStorage(key, fallback){try{return JSON.parse(localStorage.getItem(key)) ?? fallback;}catch{return fallback;}}
function persist(key, value){try{localStorage.setItem(key, JSON.stringify(value));return true;}catch{toast('浏览器未允许保存或存储已满，当前页面仍可继续体验');return false;}}
const topics = [];
const storedSaved = readStorage('tide-saved', []);
let saved = new Set((Array.isArray(storedSaved) ? storedSaved : []).filter(id => typeof id === 'string' && /^(session|idea|todo|task)-[\w-]+$/.test(id)));
let view = location.hash === '#saved' ? 'saved' : 'discover';
let query = '', order = [], toastTimer;
