'use strict';

const panel = document.getElementById('right-content');
let latestRequest = 0;

const menuToggle = document.getElementById('menu-toggle');
menuToggle.addEventListener('click', () => {
  const open = menuToggle.getAttribute('aria-expanded') === 'true';
  menuToggle.setAttribute('aria-expanded', String(!open));
});
document.getElementById('left-menu').addEventListener('click', event => {
  if (event.target.closest('button') && menuToggle.offsetWidth) {
    menuToggle.setAttribute('aria-expanded', 'false');
    menuToggle.focus();
  }
});

async function loadContent(url, formData) {
  const requestId = ++latestRequest;
  panel.inert = true;
  try {
    const response = await fetch(url, {
      method: formData ? 'POST' : 'GET',
      body: formData,
      headers: {'X-Requested-With': 'XMLHttpRequest'},
      mode: 'same-origin',
    });
    if (response.redirected && new URL(response.url).pathname === '/login') {
      window.location.assign(response.url);
      return;
    }
    const html = await response.text();
    if (requestId !== latestRequest) return;
    if (response.status >= 500) {
      panel.textContent = '처리 중 오류가 발생했습니다. 잠시 후 다시 시도하세요.';
      return;
    }
    panel.innerHTML = html;
    const current = new URL(response.url).pathname;
    for (const item of document.querySelectorAll('#left-menu [data-url]')) {
      if (new URL(item.dataset.url, document.baseURI).pathname === current) {
        item.setAttribute('aria-current', 'page');
      } else {
        item.removeAttribute('aria-current');
      }
    }
  } catch {
    if (requestId === latestRequest) panel.textContent = '서버에 연결할 수 없습니다.';
  } finally {
    if (requestId === latestRequest) panel.inert = false;
  }
}

// Delegate events so replacing a panel never duplicates handlers. / 패널 교체 시 이벤트 처리기가 중복되지 않도록 이벤트를 위임한다.
document.getElementById('content').addEventListener('click', event => {
  const button = event.target.closest('button, a');
  if (!button) return;
  if (button.dataset.url || button.matches('.pagination a, .asset-cancel')) {
    event.preventDefault();
    loadContent(button.dataset.url || button.href);
  } else if (button.matches('.toggle-btn')) {
    const expanded = button.getAttribute('aria-expanded') === 'true';
    const detail = document.getElementById(button.getAttribute('aria-controls'));
    detail.style.display = expanded ? 'none' : 'block';
    button.setAttribute('aria-expanded', String(!expanded));
    button.textContent = expanded ? '▼' : '▲';
  }
});

panel.addEventListener('submit', async event => {
  const form = event.target;
  if (form.matches('.csv-export, .report-export')) return;
  event.preventDefault();
  if (form.matches('.asset-delete') && !window.confirm('정말 삭제하시겠습니까?')) return;
  if (form.matches('.publish-controls') && !window.confirm('확정 후에는 수정할 수 없습니다. 통제 연결을 확정할까요?')) return;
  if (form.matches('.role-change')) {
    const role = form.elements.namedItem('lv');
    const account = form.elements.namedItem('username').value;
    if (role.selectedOptions[0].defaultSelected) {
      window.alert('현재 역할과 같습니다. 변경할 역할을 선택하세요.');
      return;
    }
    if (!window.confirm(`${account} 계정을 ${role.selectedOptions[0].textContent} 역할로 변경할까요? 기존 세션이 종료됩니다.`)) return;
  }
  if (form.matches('.sla-change')) {
    const changed = Array.from(form.querySelectorAll('input[type=number]'))
      .filter(input => input.value !== input.defaultValue)
      .map(input => `${input.labels[0].textContent.trim()}  ${input.defaultValue} → ${input.value}`);
    if (!changed.length) {
      window.alert('변경한 기한이 없습니다.');
      return;
    }
    if (!window.confirm(`다음 배정부터 변경된 기한을 적용할까요?\n${changed.join('\n')}`)) return;
  }
  if (form.matches('.monthly-create')) {
    const month = form.elements.namedItem('month').selectedOptions[0].textContent.trim();
    if (!window.confirm(`${month}\n월간 보안 보고서를 생성할까요? 생성 후에는 수정하거나 다시 만들 수 없습니다.`)) return;
  }
  const data = new FormData(form, event.submitter);
  // A named control can shadow the form's action property. / 이름이 있는 폼 요소가 폼의 action 속성을 가릴 수 있다.
  const target = new URL(form.getAttribute('action'), document.baseURI);
  if (form.method === 'get') {
    target.search = new URLSearchParams(data);
    await loadContent(target);
    return;
  }
  if (event.submitter) event.submitter.disabled = true;
  try {
    await loadContent(target, data);
  } finally {
    if (event.submitter) event.submitter.disabled = false;
  }
});

panel.addEventListener('input', event => {
  if (event.target.id === 'passwd') {
    const field = event.target;
    const missing = field.minLength - Array.from(field.value).length;
    const message = field.value && missing > 0 ? `${missing}자 더 입력하세요.` : '';
    field.setCustomValidity(message);
    panel.querySelector('#password-help').textContent = message;
    return;
  }
  if (event.target.id !== 'search-input') return;
  const filter = event.target.value.trim().toLowerCase();
  const rows = panel.querySelectorAll('table.asset-info tbody tr');
  for (const row of rows) {
    row.hidden = !row.textContent.toLowerCase().includes(filter);
  }
  const empty = !Array.from(rows).some(row => !row.hidden);
  panel.querySelector('#asset-no-match').hidden = !empty;
  panel.querySelector('.asset-list').hidden = empty;
});

panel.addEventListener('change', event => {
  if (event.target.id !== 'system-select') return;
  const checklist = panel.querySelector('#checklist');
  checklist.value = '';
  for (const option of checklist.querySelectorAll('[data-platform]')) {
    option.disabled = option.hidden = option.dataset.platform !== event.target.value;
  }
  const options = checklist.querySelectorAll('[data-platform]');
  panel.querySelector('#platform-hint').hidden = !options.length || Array.from(options).some(option => !option.disabled);
});
