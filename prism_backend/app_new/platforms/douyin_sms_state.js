() => {
  const vis = e => !!(e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
  const body = document.body.innerText || '';
  const hints = ['身份验证', '短信身份验证', '接收短信验证码',
                 '短信已发送至', '已发送', '后重新发送', '重新发送', '重新获取'];
  const hasDialog = hints.some(h => body.includes(h));
  const inputs = [...document.querySelectorAll('input')];
  const buttons = [...document.querySelectorAll('button,[role="button"]')];
  const sendControl = button => vis(button) && !button.disabled &&
    button.getAttribute('aria-disabled') !== 'true' &&
    /^(获取验证码|发送验证码|发送短信验证码|获取短信验证码)$/.test((button.innerText || '').trim());
  for (const [inputIndex, input] of inputs.entries()) {
    if (!vis(input) || input.disabled || input.readOnly) continue;
    const label = [input.placeholder, input.name, input.id, input.getAttribute('aria-label')].join(' ');
    if (!/验证码|verification|otp|\bcode\b/i.test(label) &&
        !['tel', 'number'].includes(input.type) && input.inputMode !== 'numeric' &&
        input.autocomplete !== 'one-time-code') continue;

    // The page behind the verification panel can contain its own code input.
    // Never use document.body as evidence that such an input belongs to the panel.
    let scope = input.parentElement;
    while (scope && scope !== document.body) {
      const text = scope.innerText || '';
      if (/短信已发送至|短信已发送|后重新发送|重新发送|重新获取/.test(text) ||
          (/身份验证|短信验证码|接收短信验证码/.test(text) &&
            (buttons.some(button => scope.contains(button) && sendControl(button)) ||
             /(?:^|\n)\s*(?:验证|确定|提交|下一步|登录)\s*(?:\n|$)/.test(text)))) break;
      scope = scope.parentElement;
    }
    if (!scope || scope === document.body) continue;
    const text = scope.innerText || '';
    const pm = text.match(/1[0-9*]{5,15}/);
    const sm = text.match(/(\d+)\s*(?:s|秒)\s*后.*(?:发送|重新发送)/);
    const errline = text.split('\n').find(
      t => /验证码.*(?:错误|不正确|过期|失效)|验证失败|操作频繁/.test(t)) || '';
    const sendIndex = buttons.findIndex(button => scope.contains(button) && sendControl(button));
    const sent = /短信已发送|验证码已发送/.test(text) || !!sm;
    return {stage: 'code', input_index: inputIndex,
            sent, send_index: sendIndex === -1 ? null : sendIndex, phone: pm ? pm[0] : '',
            resend_after: sm ? Number(sm[1]) : 0, error: errline};
  }
  if (hasDialog) return {stage: 'choose', sent: false, phone: '', resend_after: 0, error: ''};
  return null;
}