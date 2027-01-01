const { test, expect } = require('@playwright/test');
const { loginAs } = require('../helpers/auth');
const taskId = '11111111-1111-4111-8111-111111111111';

async function fixture(page) {
  await loginAs(page);
  let execution = null;
  let executeCount = 0;
  await page.route('**/api/recommendations/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    let data;
    if(path.endsWith('/preferences')) data = {enabled:false,send_time:'09:00',email:'test@example.com',worker:{online:true,ai_ready:true}};
    else if(path.endsWith('/tasks/'+taskId+'/execute')) {
      executeCount++;
      execution={status:'completed',email_status:'sent',jira_comment_status:'sent',result:{status:'needs_input',result:'<script>안전한 텍스트로 표시</script>',limitations:'재현 로그가 필요합니다.'}};
      data={id:'run'};
    }
    else if(path.endsWith('/tasks/'+taskId)) data={id:taskId,title:'재현 조건 하나 기록',issue_key:'TEST-1',minutes:1,action:'오류 메시지 하나를 기록합니다.',starter:'오류 메시지: [문구]',completion:'메시지가 기록됨',expires_at:new Date(Date.now()+86400000).toISOString(),context:{issue:{key:'TEST-1',summary:'로그인 오류',description:'로그인 중 오류',url:'https://jira.example/browse/TEST-1'}},execution};
    else if(path.endsWith('/tasks')) data=[{id:taskId,title:'재현 조건 하나 기록',minutes:1,issue_key:'TEST-1',issue_summary:'로그인 오류',action:'오류 메시지 하나를 기록합니다.',starter:'오류 메시지: [문구]',completion:'메시지 하나가 기록됨'}];
    else if(path.endsWith('/runs')) data=[];
    else data={id:'run'};
    await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(data)});
  });
  return () => executeCount;
}

test('메일 링크 GET은 실행하지 않고 컨텍스트와 확인 버튼을 보여준다', async ({ page }) => {
  const count = await fixture(page);
  await page.goto('/recommendations?task='+taskId);
  await expect(page.locator('#task-title')).toHaveText('재현 조건 하나 기록');
  await expect(page.locator('#execute')).toBeEnabled();
  expect(count()).toBe(0);
  await expect(page.locator('#tasks')).toContainText('오류 메시지: [문구]');
  await expect(page.locator('#task-starter')).toHaveText('오류 메시지: [문구]');
  await page.getByText('AI에게 전달할 Jira 컨텍스트 확인').click();
  await expect(page.locator('#task-context')).toContainText('로그인 중 오류');
  await page.locator('#execute').click();
  await expect(page.locator('#execute')).toBeDisabled();
  await expect(page.locator('#execution')).toContainText('추가 정보 필요');
  await expect(page.locator('#execution pre')).toHaveText('<script>안전한 텍스트로 표시</script>');
  expect(await page.locator('#execution script').count()).toBe(0);
  expect(count()).toBe(1);
});

test('미인증 메일 링크의 작업 ID는 로그인 복귀 경로에 유지된다', async ({ page }) => {
  await page.goto('/recommendations?task='+taskId);
  await expect(page).toHaveURL('http://localhost:60021/');
  expect(await page.evaluate(()=>localStorage.getItem('jira_manage_auth_redirect'))).toBe('/recommendations?task='+taskId);
  await expect(page.locator('#login-modal')).toBeVisible();
});
