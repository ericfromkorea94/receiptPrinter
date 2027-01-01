const { test, expect } = require('@playwright/test');
const fs = require('fs');
const path = require('path');

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });
for (const [file, handler, handle] of [
  ['manage_task.html', 'startDrag', 'drag-handle'],
  ['arrange_task.html', 'startCardDrag', 'drag-handle'],
  ['arrange_task.html', 'startEpicDrag', 'epic-drag-handle'],
  ['arrange_subtask.html', 'startCardDrag', 'drag-handle'],
  ['arrange_subtask.html', 'startTaskDrag', 'task-drag-handle'],
  ['print.html', null, 'drag-handle'],
]) {
  test(`${file} ${handler || 'board'} touch requires handle`, async ({ page }) => {
    await page.route('**/*', route => {
      const name = new URL(route.request().url()).pathname.split('/').pop();
      const asset = path.join(__dirname, '../../fe', name);
      if (name && fs.existsSync(asset) && fs.statSync(asset).isFile()) return route.fulfill({ path: asset });
      return route.fulfill({ json: [] });
    });
    await page.addInitScript(() => localStorage.setItem('jira_manage_auth_token', 'test'));
    await page.goto('/' + file);
    const result = await page.evaluate(({ handler, handle }) => {
      const list = document.createElement('ul');
      list.innerHTML = `<li class="job-item item-card task-card"><span class="title">Ticket</span><span class="${handle}">⠿</span></li>`;
      document.body.append(list);
      const card = list.firstChild;
      if (!handler) initDrag(list, 'backlog');
      function fire(selector, pointerType) {
        const target = card.querySelector(selector);
        const event = new PointerEvent('pointerdown', { bubbles: true, cancelable: true, pointerType });
        if (handler) target.addEventListener('pointerdown', e => {
          if (handler === 'startDrag') window[handler](e, 'task', 'missing');
          else window[handler](e, 'missing', '');
        }, { once: true });
        target.dispatchEvent(event);
        return event.defaultPrevented;
      }
      return [fire('.title', 'touch'), fire('.' + handle, 'touch'), fire('.title', 'mouse'), getComputedStyle(card.querySelector('.' + handle)).touchAction];
    }, { handler, handle });
    expect(result).toEqual([false, true, true, 'none']);
  });
}
