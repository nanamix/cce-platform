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

panel.addEventListener('input', event => {
  if (event.target.form?.id === 'upload-form') {
    document.getElementById('xml-preview').textContent = '';
  }
});

panel.addEventListener('submit', async event => {
  const form = event.target;
  if (form.matches('.csv-export, .report-export')) return;
  event.preventDefault();
  if (form.id === 'asset-form') {
    const address = form.elements.namedItem('ip_address');
    address.value = address.value.trim();
    validateAddress(address);
    if (!address.reportValidity()) return;
  }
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
  if (form.id === 'upload-form' && event.submitter?.value === 'preview') {
    data.set('operation', 'preview');
    const output = form.querySelector('#xml-preview');
    output.textContent = 'XML 형식 검사 중…';
    form.inert = true;
    try {
      const response = await fetch(target, {
        method: 'POST', body: data, mode: 'same-origin', redirect: 'error',
        headers: {'X-Requested-With': 'XMLHttpRequest'},
      });
      output.textContent = [200, 400].includes(response.status)
        ? await response.text() : '검사할 수 없습니다. 권한과 파일 크기를 확인하세요.';
    } catch {
      output.textContent = '서버 연결과 로그인 상태를 확인하세요.';
    } finally {
      form.inert = false;
    }
    return;
  }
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

function addressIssue(raw) {
  const value = raw.trim();
  if (!value) return 'IP 주소를 입력하세요.';
  if (value.includes('/')) return '주소 범위 대신 IP 주소 하나를 입력하세요. 예: 192.0.2.10';
  if (value.includes('%')) return '인터페이스 이름(%en0 등)을 제외하세요.';
  if (/^\d+(?:\.\d+){3}:/.test(value) || value.startsWith('[')) return '포트 번호와 대괄호 없이 주소만 입력하세요.';
  if (value.includes(':')) {
    if (/^[0-9a-f:.]+$/i.test(value)) {
      try {
        new URL('http://[' + value + ']/');
        return '';
      } catch { /* Fall through to the IPv6 hint. */ }
    }
    return 'IPv6 형식을 확인하세요. 예: 2001:db8::10';
  }
  const parts = value.split('.');
  if (parts.length !== 4) return 'IPv4는 점으로 구분한 숫자 4개가 필요합니다. 예: 192.0.2.10';
  for (const [index, part] of parts.entries()) {
    if (!/^[0-9]{1,3}$/.test(part) || Number(part) > 255) return (index + 1) + '번째 값은 0~255 사이의 숫자여야 합니다.';
    if (part.length > 1 && part.startsWith('0')) return (index + 1) + '번째 숫자 앞의 불필요한 0을 지우세요.';
  }
  return '';
}

function validateAddress(field) {
  const issue = addressIssue(field.value);
  field.setCustomValidity(issue);
  field.setAttribute('aria-invalid', String(Boolean(issue)));
  field.form.querySelector('#ip-help').textContent = issue ||
    (field.value.includes(':') ? 'IPv6' : 'IPv4') + ' 주소 형식이 맞습니다.';
}

panel.addEventListener('input', event => {
  if (event.target.id === 'ip_address') {
    validateAddress(event.target);
    return;
  }
  if (event.target.id === 'custom-platform') {
    const name = event.target.value.trim();
    const ok = /^[A-Za-z0-9가-힣][A-Za-z0-9가-힣 ._+-]{0,19}$/.test(name);
    event.target.setCustomValidity(ok ? '' : '한글·영문·숫자로 시작하고 공백 및 . _ + - 만 추가할 수 있습니다.');
    return;
  }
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
  if (event.target.id === 'platform') {
    const select = event.target;
    const custom = panel.querySelector('#custom-platform');
    custom.required = select.value === '__custom__';
    custom.disabled = custom.hidden = !custom.required;
    panel.querySelector('#platform-help').textContent = !select.value
      ? 'XML 자동 연결은 ‘XML 점검 지원’ 그룹만 가능합니다.'
      : select.selectedOptions[0].hasAttribute('data-xml')
        ? 'XML 점검 지원 · 시스템 코드 ' + select.value
        : '자산 관리 전용 · XML 자동 연결은 지원하지 않습니다.';
    return;
  }
  if (event.target.id !== 'system-select') return;
  const checklist = panel.querySelector('#checklist');
  checklist.value = '';
  for (const option of checklist.querySelectorAll('[data-platform]')) {
    option.disabled = option.hidden = option.dataset.platform !== event.target.value;
  }
  const options = checklist.querySelectorAll('[data-platform]');
  panel.querySelector('#platform-hint').hidden = !options.length || Array.from(options).some(option => !option.disabled);
});
