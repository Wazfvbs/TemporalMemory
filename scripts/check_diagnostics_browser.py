"""Local browser smoke test. Uses Mock diagnostic server, never a model service."""
import json
import re
import time
from pathlib import Path
import httpx
from playwright.sync_api import sync_playwright

root=Path('runs/observability/browser-check')
root.mkdir(parents=True,exist_ok=True)
with sync_playwright() as p:
    browser=p.chromium.launch(channel='msedge',headless=True)
    page=browser.new_page(viewport={'width':1440,'height':1050},reduced_motion='reduce')
    errors=[]
    page.on('pageerror',lambda error: errors.append(str(error)))
    page.goto('http://127.0.0.1:8010/?backend=next')
    page.get_by_role('heading',name='开发诊断').wait_for()
    page.get_by_placeholder('输入一条记忆，例如：我喜欢 Python').fill('我喜欢 Python')
    page.get_by_role('button',name='写入记忆',exact=True).click()
    page.get_by_role('button',name='写入记忆',exact=True).wait_for(state='visible')
    page.locator('.diagnostic-call').filter(has_text='S.extract').wait_for(timeout=20000)
    page.locator('.diagnostic-call').filter(has_text='S.extract').click()
    page.locator('.diagnostic-detail pre').filter(has_text='Python').first.wait_for()
    page.locator('.diagnostic-map .react-flow__node').first.wait_for(state='visible')
    page.wait_for_timeout(500)
    page.locator('.run-diagnostics').screenshot(path=str(root/'workbench.png'))
    page.get_by_placeholder('自然语言提问，例如：我喜欢什么编程语言？').fill('我喜欢什么编程语言')
    page.get_by_role('button',name='查询',exact=True).click()
    page.locator('.diagnostic-call').filter(has_text='S.answer').wait_for(timeout=20000)
    page.locator('.diagnostic-call').filter(has_text='S.answer').click()
    page.get_by_role('heading',name=re.compile(r'^回答 ·')).wait_for()
    run_id=page.url.split('run=')[-1]
    local=httpx.get(f'http://127.0.0.1:8010/api/rebuild/runs/{run_id}/observations').json()
    trace_id=local['spans'][0]['trace_id']
    for attempt in range(20):
        remote=httpx.get('http://127.0.0.1:6006/v1/projects/TemporalMemory-next/spans',params={'limit':100}).json().get('data',[])
        matching=[s for s in remote if s['context']['trace_id']==trace_id]
        if len(matching)==len(local['spans']): break
        time.sleep(.5)
    assert {s['span_id'] for s in local['spans']}=={s['context']['span_id'] for s in matching}, 'Phoenix export IDs mismatch'
    (root/'phoenix-verification.json').write_text(json.dumps({'run_id':run_id,'trace_id':trace_id,'local_spans':len(local['spans']),'received_spans':len(matching)},indent=2),encoding='utf-8')
    page.reload()
    page.locator('.diagnostic-call').filter(has_text='S.answer').wait_for(timeout=10000)
    page.locator('.run-diagnostics').screenshot(path=str(root/'query.png'))
    page.goto('http://127.0.0.1:8010/diagnostics/kedro/')
    page.get_by_text('Kedro-Viz 架构对照',exact=False).wait_for()
    page.wait_for_timeout(2500)
    assert page.locator('.pipeline-node').count()>=8, 'Kedro module nodes did not render'
    assert not page.get_by_text("Oops, there's nothing to see here").is_visible()
    page.screenshot(path=str(root/'kedro.png'))
    page.goto('http://127.0.0.1:6006/')
    page.wait_for_timeout(1500)
    page.screenshot(path=str(root/'phoenix.png'))
    (root/'result.json').write_text(json.dumps({'page_errors':errors,'checks':['Mock write','Mock query','input/output inspector','run replay after refresh','Kedro module nodes','Phoenix page','Phoenix exact trace/span IDs'],'paid_calls':0},ensure_ascii=False,indent=2),encoding='utf-8')
    browser.close()
    assert not errors, errors
print('Browser smoke passed')
