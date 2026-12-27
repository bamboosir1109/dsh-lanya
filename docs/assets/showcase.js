// Public demonstration: no runtime API, account, analytics or external scripts.
const dashboard = document.getElementById('dashboard');
const tabs = [...document.querySelectorAll('[data-view]')];
function selectView(name, focus = false) {
  const selected = tabs.find(tab => tab.dataset.view === name);
  if (!selected) return;
  for (const tab of tabs) {
    const active = tab === selected;
    tab.setAttribute('aria-selected', String(active));
    tab.tabIndex = active ? 0 : -1;
    document.getElementById('view-' + tab.dataset.view).hidden = !active;
  }
  document.getElementById('current-view').textContent = selected.textContent.trim();
  if (focus) selected.focus();
}
for (const tab of tabs) {
  tab.addEventListener('click', () => selectView(tab.dataset.view));
  tab.addEventListener('keydown', event => {
    const index = tabs.indexOf(tab);
    const next = ['ArrowRight', 'ArrowDown'].includes(event.key) ? (index + 1) % tabs.length
      : ['ArrowLeft', 'ArrowUp'].includes(event.key) ? (index + tabs.length - 1) % tabs.length
      : event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : -1;
    if (next < 0) return;
    event.preventDefault();
    selectView(tabs[next].dataset.view, true);
  });
}
document.getElementById('theme-toggle').addEventListener('click', event => {
  const dark = dashboard.classList.toggle('demo-dark');
  event.currentTarget.setAttribute('aria-pressed', String(dark));
  event.currentTarget.textContent = dark ? '切换浅色' : '切换深色';
});
document.getElementById('memory-query').addEventListener('input', event => {
  const query = event.target.value.trim().toLocaleLowerCase();
  let matches = 0;
  for (const card of document.querySelectorAll('#memory-results article')) {
    card.hidden = !(card.dataset.search + card.textContent).toLocaleLowerCase().includes(query);
    if (!card.hidden) matches++;
  }
  document.getElementById('memory-empty').hidden = matches > 0;
});
document.querySelector('[data-copy]').addEventListener('click', async event => {
  const status = document.getElementById('copy-result');
  const text = document.getElementById(event.currentTarget.dataset.copy).textContent;
  try { await navigator.clipboard.writeText(text); status.textContent = '已复制'; }
  catch { status.textContent = '未能复制，请手动选择上方命令。'; }
});

const goal = document.getElementById('sample-goal');
const rows = [...document.querySelectorAll('.bench-row')];
function compareSampleTimes() {
  const seconds = goal.valueAsNumber;
  document.getElementById('sample-seconds').value = seconds + ' 秒';
  let slow = 0;
  for (const row of rows) {
    const over = Number(row.dataset.ms) > seconds * 1000;
    row.classList.toggle('over', over);
    if (over) slow++;
  }
  document.getElementById('bench-verdict').textContent = slow
    ? rows.length + ' 项均已完成，' + slow + ' 项超出目标。'
    : rows.length + ' 项均在目标时间内完成。';
}
goal.addEventListener('input', compareSampleTimes);
compareSampleTimes();

const theme = document.getElementById('theme-toggle');
if (window.matchMedia('(prefers-color-scheme: dark)').matches) {
  dashboard.classList.add('demo-dark');
  theme.setAttribute('aria-pressed', 'true');
  theme.textContent = '切换浅色';
}

// Shared links point only to the built-in examples.
const preview = new URLSearchParams(location.search);
selectView(preview.get('view'));
