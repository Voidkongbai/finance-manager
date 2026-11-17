// 历史原生UI/Token版辅助，不适用于当前Vue账号认证，不作为新版本证据。
/* 仅供挂载浏览器执行的合成验收；不随 Web 页面加载，不使用真实账目。 */
window.uiTest = (() => {
  const $ = (s) => document.querySelector(s);
  const assert = (v, text) => {if (!v) throw new Error(text);};
  const results = [];
  function until(test, description = '页面更新') {
    return new Promise((resolve, reject) => {
      let timer; const observer = new MutationObserver(check);
      function check() {if (test()) {observer.disconnect(); clearTimeout(timer); resolve();}}
      observer.observe(document.documentElement, {childList: true, subtree: true, attributes: true, characterData: true});
      timer = setTimeout(() => {observer.disconnect(); reject(new Error('超时：' + description));}, 8000); check();
    });
  }
  const idle = () => document.body.getAttribute('aria-busy') === 'false' && ![...document.querySelectorAll('button')].some((b) => b.textContent === '处理中…');
  function fill(selector, data) {
    const form = $(selector);
    for (const [name, value] of Object.entries(data)) {
      const input = form.elements.namedItem(name); assert(input, '缺少字段 ' + name);
      if (input.type === 'checkbox') input.checked = value; else input.value = value;
      input.dispatchEvent(new Event('change', {bubbles: true}));
    }
  }
  async function submit(selector, data, condition = () => true) {
    const form = $(selector); fill(selector, data); assert(form.checkValidity(), '表单校验失败 ' + selector);
    form.requestSubmit(); await until(() => idle() && condition(), selector);
    assert($('#error').hidden, $('#error').textContent);
    const error = form.querySelector('.dialog-error'); assert(!error || error.hidden, error?.textContent);
  }
  const option = (selector, text) => [...$(selector).options].find((o) => o.textContent.includes(text))?.value;
  async function accounts() {
    $('[data-page=accounts]').click();
    await submit('#account-form', {name: '示例银行卡', type: 'bank', opening_balance: '1000.00'}, () => $('#account-cards').children.length === 1);
    await submit('#account-form', {name: '示例现金', type: 'cash', opening_balance: '0.00'}, () => $('#account-cards').children.length === 2);
    await submit('#account-form', {name: '示例信用卡', type: 'credit', opening_balance: '-200.00'}, () => $('#account-cards').children.length === 3);
    assert($('#metric-balance').textContent === '800.00 CNY', '开户净额');
    $('[data-page=categories]').click();
    await submit('#category-form', {name: '工资', kind: 'income'}, () => $('#income-categories').children.length === 1 && $('#income-categories').textContent.includes('工资'));
    await submit('#category-form', {name: '餐饮', kind: 'expense'}, () => $('#expense-categories').textContent.includes('餐饮'));
    results.push('账户及分类创建、负开户余额'); return results;
  }
  async function transactions() {
    $('[data-page=transactions]').click();
    $('#tx-kind').value = 'income'; $('#tx-kind').dispatchEvent(new Event('change'));
    await submit('#transaction-form', {date: '2026-01-01', amount: '500.00', destination_account_id: option('#tx-destination', '示例银行卡'), category_id: option('#tx-category', '工资'), memo: '合成工资'}, () => $('#tx-total').textContent.includes('共 1 笔'));
    $('#tx-kind').value = 'expense'; $('#tx-kind').dispatchEvent(new Event('change'));
    await submit('#transaction-form', {date: '2026-01-02', amount: '50.00', source_account_id: option('#tx-source', '示例信用卡'), category_id: option('#tx-category', '餐饮'), memo: '合成午餐'}, () => $('#tx-total').textContent.includes('共 2 笔'));
    $('#tx-kind').value = 'repayment'; $('#tx-kind').dispatchEvent(new Event('change'));
    await submit('#transaction-form', {date: '2026-01-03', amount: '100.00', source_account_id: option('#tx-source', '示例银行卡'), destination_account_id: option('#tx-destination', '示例信用卡'), memo: '合成还款'}, () => $('#tx-total').textContent.includes('共 3 笔'));
    const expenseRow = [...$('#transaction-rows').rows].find((r) => r.textContent.includes('合成午餐'));
    [...expenseRow.querySelectorAll('button')].find((b) => b.textContent === '退款').click();
    await until(() => [...$('#refund-of').options].some((o) => o.selected && o.value), '原支出加载');
    await submit('#transaction-form', {date: '2026-01-04', amount: '10.00', destination_account_id: option('#tx-destination', '示例银行卡'), memo: '合成退款'}, () => $('#tx-total').textContent.includes('共 4 笔'));
    $('#tx-kind').value = 'transfer'; $('#tx-kind').dispatchEvent(new Event('change'));
    await submit('#transaction-form', {date: '2026-01-05', amount: '25.00', source_account_id: option('#tx-source', '示例银行卡'), destination_account_id: option('#tx-destination', '示例现金'), memo: '合成转账'}, () => $('#tx-total').textContent.includes('共 5 笔'));
    assert($('#metric-balance').textContent === '1260.00 CNY', '交易后净额');
    assert($('#metric-expense').textContent === '40.00 CNY', '还款排除消费及退款冲减');
    await submit('#tx-filter', {kind: 'refund'}, () => $('#tx-total').textContent.includes('共 1 笔'));
    assert($('#transaction-rows').textContent.includes('合成退款'), '退款筛选');
    $('#reset-filter').click(); await until(() => $('#tx-total').textContent.includes('共 5 笔'));
    $('[data-page=overview]').click();
    await submit('#stats-filter', {start_date: '2026-01-04', end_date: '2026-01-04'}, () => $('#metric-expense').textContent === '-10.00 CNY');
    assert($('#metric-income').textContent === '0.00 CNY', '日期范围');
    $('#reset-stats').click(); await until(() => $('#metric-income').textContent === '500.00 CNY');
    results.push('收入/支出/还款/退款/转账、筛选、包含首尾日统计'); return results;
  }
  async function retryAndVoid() {
    $('[data-page=transactions]').click(); $('#tx-kind').value = 'expense'; $('#tx-kind').dispatchEvent(new Event('change'));
    const originalFetch = window.fetch; let drop = true; const keys = [];
    window.fetch = async (url, init) => {
      if (String(url).endsWith('/transactions') && init?.method === 'POST' && JSON.parse(init.body).memo === '网络重试合成验证') {
        keys.push(JSON.parse(init.body).external_key);
        const response = await originalFetch(url, init);
        if (drop) {drop = false; throw new TypeError('Synthetic lost response');}
        return response;
      }
      return originalFetch(url, init);
    };
    try {
      const values = {date: '2026-01-06', amount: '0.10', source_account_id: option('#tx-source', '示例银行卡'), category_id: option('#tx-category', '餐饮'), memo: '网络重试合成验证'};
      fill('#transaction-form', values); $('#transaction-form').requestSubmit();
      await until(() => idle() && !$('#error').hidden && $('#error').textContent.includes('网络连接失败'));
      assert($('#tx-amount').value === '0.10', '网络失败保留输入');
      await submit('#transaction-form', {}, () => $('#tx-total').textContent.includes('共 6 笔'));
      assert(keys.length === 2 && keys[0] === keys[1], '重试复用同键');
      assert($('#metric-balance').textContent === '1259.90 CNY', '不能重复扣款');
    } finally {window.fetch = originalFetch;}
    const row = [...$('#transaction-rows').rows].find((r) => r.textContent.includes('网络重试合成验证'));
    [...row.querySelectorAll('button')].find((b) => b.textContent === '作废').click();
    await submit('#void-form', {reason: '合成验证作废', confirm: true}, () => !$('#void-dialog').open && $('#tx-total').textContent.includes('共 5 笔'));
    assert($('#metric-balance').textContent === '1260.00 CNY', '作废恢复余额');
    const original = [...$('#transaction-rows').rows].find((r) => r.textContent.includes('合成午餐'));
    [...original.querySelectorAll('button')].find((b) => b.textContent === '作废').click();
    fill('#void-form', {reason: '不得绕过退款限制', confirm: true}); $('#void-form').requestSubmit();
    await until(() => idle() && !$('#void-form .dialog-error').hidden);
    assert($('#void-form .dialog-error').textContent.includes('有效退款'), '作废联动错误可读');
    $('#void-dialog [data-close]').click(); results.push('网络响应丢失重试仅记一笔、作废确认及退款联动'); return results;
  }
  async function excelRoundTrip() {
    $('[data-page=excel]').click();
    const ledger = $('#ledger-select').value;
    // 经真实导出接口取得合成工作簿，放入同一页面文件选择器，之后只用 UI 预览和提交。
    const content = await (await fetch(`/api/ledgers/${ledger}/excel/export`)).blob();
    window.uiExportBlob = content;
    $('#new-ledger-button').click();
    await submit('#ledger-form', {name: 'Excel 往返账本', currency: 'CNY'}, () => !$('#ledger-dialog').open && $('#ledger-select').selectedOptions[0].textContent.includes('Excel 往返账本'));
    $('[data-page=excel]').click();
    const transfer = new DataTransfer(); transfer.items.add(new File([content], 'roundtrip.xlsx', {type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));
    $('#import-file').files = transfer.files; $('#import-file').dispatchEvent(new Event('change'));
    assert($('#commit-import').disabled, '未预览不可提交');
    await submit('#import-form', {}, () => !$('#commit-import').disabled);
    assert($('#import-result').textContent.includes('尚未写入'), '先预览');
    assert($('#metric-balance').textContent === '0.00 CNY', '预览不写库');
    // 更换文件使旧预览失效，即使文件内容一致也必须再预览。
    $('#import-file').dispatchEvent(new Event('change')); assert($('#commit-import').disabled, '换文件清除预览');
    await submit('#import-form', {}, () => !$('#commit-import').disabled);
    $('#commit-import').click(); await until(() => idle() && $('#import-stage').textContent === '已提交');
    assert($('#metric-balance').textContent === '1260.00 CNY', 'Excel 往返余额');
    assert($('#metric-expense').textContent === '40.00 CNY', 'Excel 往返统计');
    results.push('Excel 导出、预览不落库、换文件失效、显式提交往返'); return results;
  }
  async function xssAndRace() {
    const imported = $('#ledger-select').value;
    $('[data-page=categories]').click();
    await submit('#category-form', {name: '<img src=x onerror=alert(1)>', kind: 'expense'}, () => $('#expense-categories').textContent.includes('<img'));
    assert(!$('#expense-categories img'), '外部名称只能是文本');
    $('#new-ledger-button').click();
    await submit('#ledger-form', {name: '隔离验证空账本', currency: 'USD'}, () => !$('#ledger-dialog').open && $('#ledger-select').selectedOptions[0].textContent.includes('隔离验证空账本'));
    const empty = $('#ledger-select').value;
    let release, captured; const whenCaptured = new Promise((resolve) => {captured = resolve;});
    const originalFetch = window.fetch;
    window.fetch = async (url, init) => {
      const response = await originalFetch(url, init);
      if (String(url) === `/api/ledgers/${imported}/accounts`) {await new Promise((resolve) => {release = resolve; captured();});}
      return response;
    };
    try {
      $('#ledger-select').value = imported; $('#ledger-select').dispatchEvent(new Event('change'));
      await whenCaptured;
      $('#ledger-select').value = empty; $('#ledger-select').dispatchEvent(new Event('change'));
      await until(() => idle() && $('#metric-balance').textContent === '0.00 USD');
      release(); await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame);
      assert($('#metric-balance').textContent === '0.00 USD' && $('#tx-source').options.length === 1, '异步旧账本响应不能回写');
      assert($('#import-file').files.length === 0 && $('#commit-import').disabled, '换账本清除文件及预览');
    } finally {window.fetch = originalFetch; if (release) release();}
    $('#ledger-select').value = imported; $('#ledger-select').dispatchEvent(new Event('change'));
    await until(() => idle() && $('#metric-balance').textContent === '1260.00 CNY');
    $('[data-page=overview]').click(); results.push('外部名称 XSS 防护、延迟响应不串账、切换清除表单与导入'); return results;
  }
  return {accounts, transactions, retryAndVoid, excelRoundTrip, xssAndRace, results, until, idle, fill, submit, option};
})();
'浏览器验收辅助已就绪';

// 客户端认证边界验收：使用明确的假密钥及受控 fetch 门禁，不读取真实凭据。
uiTest.authAndDownloads = async () => {
  const $ = (s) => document.querySelector(s);
  const originalFetch = window.fetch, originalClick = HTMLAnchorElement.prototype.click;
  const syntheticKey = 'synthetic-ui-test-value-not-a-real-credential';
  const downloads = [];
  window.fetch = async (url, init) => {
    if (String(url).startsWith('/api/')) {
      if (init?.headers?.get('Authorization') !== `Bearer ${syntheticKey}`) return new Response(JSON.stringify({detail:'需要访问密钥'}), {status:401, headers:{'Content-Type':'application/json'}});
    }
    return originalFetch(url, init);
  };
  HTMLAnchorElement.prototype.click = function() {downloads.push(this.download);};
  try {
    $('#forget-key').click(); await uiTest.until(() => !$('#error').hidden && $('#workspace').hidden);
    $('#access-key').value = syntheticKey; $('#access-form').requestSubmit();
    await uiTest.until(() => uiTest.idle() && !$('#workspace').hidden);
    if ($('#access-key').value || localStorage.length || sessionStorage.length || location.href.includes(syntheticKey) || document.body.textContent.includes(syntheticKey)) throw Error('密钥被持久化或回显');
    $('[data-page=excel]').click();
    for (const button of document.querySelectorAll('[data-download]')) {
      const count = downloads.length; button.click(); await uiTest.until(() => downloads.length === count+1 && !button.disabled);
    }
    if (downloads.join(',') !== 'template.xlsx,example.xlsx,ledger.xlsx') throw Error('下载错误');
    $('#forget-key').click(); await uiTest.until(() => $('#workspace').hidden && !$('#error').hidden);
    if ($('#import-file').files.length || !$('#commit-import').disabled) throw Error('清除密钥未清空资料');
  } finally {
    window.fetch = originalFetch; HTMLAnchorElement.prototype.click = originalClick;
  }
  $('#access-form').requestSubmit(); await uiTest.until(() => uiTest.idle() && !$('#workspace').hidden);
  uiTest.results.push('客户端401处理、仅内存密钥及携带认证下载（受控假密钥门禁）');
  return {passed:true, downloads, storageEmpty:localStorage.length===0&&sessionStorage.length===0};
};
