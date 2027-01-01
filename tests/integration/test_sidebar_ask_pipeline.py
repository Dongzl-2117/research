"""侧栏只作为问库入口：真实数据库、合成资料和模型替身。"""

import html
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

import arranging
from researchlib import ask as ask_module
from researchlib import ask_forms, ask_gather
from researchlib.llm import LLMError
from researchlib.web.app import create_app


def _article(conn, external, source='fangwei-mp', chunks=None):
    chunks = chunks or ['渠道优势来自订阅分发，价格为10美元。Synthetic evidence. ' * 12]
    body = '\n\n'.join(chunks)
    identity = conn.execute(
        "INSERT INTO articles(source_id,external_id,content_hash,title,body_md,body_text)"
        " VALUES(%s,%s,%s,%s,%s,%s) RETURNING id",
        (source, external, external, '合成研究 '+external, body, body),
    ).fetchone()['id']
    for index, text in enumerate(chunks):
        conn.execute('INSERT INTO article_chunks(article_id,ord,heading,body) VALUES(%s,%s,%s,%s)',
                     (identity, index, f'合成章节{index}', text))
    conn.commit()
    return identity


@pytest.fixture
def model(monkeypatch):
    """开头那一句的价格写错了：原文是 10 美元，核对时要去掉它。"""
    model = arranging.use(monkeypatch, lead='订阅价格为99美元')
    model.expand = '{"同义":{"渠道":["分发"]}}'
    return model


@pytest.mark.parametrize('restricted', [False, True])
def test_sidebar_async_and_original_sync_share_expansion_deep_evidence_and_checks(
    conn, settings, monkeypatch, model, restricted,
):
    identity = _article(conn, 'primary')
    _article(conn, 'other', 'fangwei-zsxq')
    calls = []
    real_retrieve = ask_gather.retrieve

    def capture(*args, **kwargs):
        calls.append((kwargs['purpose'], args[2], kwargs.get('expansions')))
        return real_retrieve(*args, **kwargs)

    monkeypatch.setattr(ask_gather, 'retrieve', capture)
    params = {'question': '渠道优势', 'source': 'fangwei-mp'}
    if restricted:
        params['article'] = identity
    with TestClient(create_app(settings)) as client:
        original = client.post('/api/v1/ask', json={**params, 'wait': True}).json()
        first = client.post('/api/v1/ask', json={**params, 'wait': False}).json()
        sidebar = client.get(f"/api/v1/answers/{first['id']}").json()
        assert original['status'] == sidebar['status'] == 'done'
        assert original['answer'] == sidebar['answer']
        assert [(p['article_id'], p['ord'], p['text']) for p in original['citations']] == [
            (p['article_id'], p['ord'], p['text']) for p in sidebar['citations']
        ]
        assert original['checks'] == sidebar['checks'] == []
        # 写错数字的那一句不给读者看，记在 stats 里；挑出来的原文照样在。
        assert '99美元' not in sidebar['answer'] and '> 渠道优势来自订阅分发，价格为10美元。' in sidebar['answer']
        [removed] = sidebar['stats']['repair']['removed']
        assert removed['sentence'].startswith('订阅价格为99美元')
        assert sidebar['scope']['article_id'] == (identity if restricted else None)
        assert all(p['source_id'] == 'fangwei-mp' for p in sidebar['citations'])
        assert 'history' not in sidebar['scope'] and 'chat' not in sidebar['scope']
        assert sidebar['stats']['expansions'] and sidebar['stats']['passages']
        assert '渠道优势' in client.get('/ask/past').text
    assert [purpose for purpose, scope, expansion in calls] == ['display', 'deep', 'display', 'deep']
    assert all(scope.source_ids == ['fangwei-mp'] for purpose, scope, expansion in calls)
    assert all(expansion for purpose, scope, expansion in calls if purpose == 'deep')
    assert model.steps() == ['expand', 'arrange', 'recheck', 'repair'] * 2
    assert model.system('arrange') == ask_forms.arrange_prompt(ask_forms.clean('free', {'question': '渠道优势'}))


def test_sidebar_old_chat_contract_is_explicitly_rejected_instead_of_silently_narrowed(conn, settings, model):
    identity = _article(conn, 'legacy')
    with TestClient(create_app(settings)) as client:
        response = client.post('/api/v1/ask', json={
            'question': '渠道优势', 'article': identity, 'chat': True,
            'history': [{'role': 'assistant', 'content': '旧回答不能变成新证据[999]'}],
        })
    assert response.status_code == 400
    assert '刷新' in response.json()['error']['message']
    assert model.calls == []
    assert conn.execute('SELECT count(*) AS n FROM llm_answers').fetchone()['n'] == 0


def test_sidebar_no_model_preserves_raw_evidence_and_scope_errors(conn, settings, monkeypatch):
    identity = _article(conn, 'raw')
    _article(conn, 'outside', 'fangwei-zsxq')
    monkeypatch.setattr(ask_module, 'llm_configured', lambda _settings: False)
    with TestClient(create_app(settings)) as client:
        raw = client.post('/api/v1/ask', json={
            'question': '渠道优势', 'article': identity, 'source': 'fangwei-mp',
        }).json()
        assert raw['id'] is None and raw['citations'] and raw['error']
        assert {p['article_id'] for p in raw['citations']} == {identity}
        for params in ({'source': 'not-enabled'}, {'author': 'Ben Thompson', 'source': 'fangwei-mp'}):
            assert client.post('/api/v1/ask', json={'question': '渠道优势', **params}).status_code == 404
        mismatch = client.post('/api/v1/ask', json={
            'question': '渠道优势', 'article': identity, 'source': 'stratechery',
        }).json()
        assert mismatch['id'] is None and mismatch['citations'] == []
    assert conn.execute('SELECT count(*) AS n FROM llm_answers').fetchone()['n'] == 0


def test_sidebar_error_retry_uses_original_answer_id_job_and_retained_scope(conn, settings, monkeypatch, model):
    identity = _article(conn, 'retry')

    def failed(*args, **kwargs):
        raise LLMError('合成模型故障')

    monkeypatch.setattr(ask_module, 'chat', failed)
    with TestClient(create_app(settings)) as client:
        first = client.post('/api/v1/ask', json={
            'question': '渠道优势', 'article': identity, 'source': 'fangwei-mp',
        }).json()
        failed_row = client.get(f"/api/v1/answers/{first['id']}").json()
        assert failed_row['status'] == 'error'
        monkeypatch.setattr(ask_module, 'chat', model)
        retried = client.post(f"/ask/{first['id']}/retry", follow_redirects=False)
        assert retried.status_code == 303 and retried.headers['location'] == f"/ask/{first['id']}"
        saved = client.get(f"/api/v1/answers/{first['id']}").json()
        assert saved['status'] == 'done' and saved['scope'] == failed_row['scope']
        assert saved['stats']['passages'] and saved['citations']
    assert conn.execute('SELECT count(*) AS n FROM llm_answers').fetchone()['n'] == 1


def test_a_running_note_shows_partial_text_and_clears_it_on_error(conn, settings, monkeypatch):
    """写在句子旁边的几句话边写边看：半截和进度先进库（status 仍是 running）；写完以正式的为准，出错时清掉半截。"""
    identity = _article(conn, 'progress')
    monkeypatch.setattr(ask_module, 'PROGRESS_EVERY', 0)
    monkeypatch.setattr(ask_module, 'llm_configured', lambda _settings: True)
    snapshots = []
    outcome = {'fail': False}

    def fake_chat(_settings, _messages, on_text=None, **_kwargs):
        on_text('渠道优势')
        snapshots.append(conn.execute(
            'SELECT status, answer, stats FROM llm_answers ORDER BY id DESC LIMIT 1'
        ).fetchone())
        conn.commit()
        if outcome['fail']:
            raise LLMError('合成模型故障')
        on_text('渠道优势来自订阅分发[1]。')
        return '渠道优势来自订阅分发[1]。', 'synthetic'

    monkeypatch.setattr(ask_module, 'chat', fake_chat)

    def ask(client, question):
        asked = {'form': 'here', 'slots': {'question': question}, 'article': identity}
        first = client.post('/api/v1/ask', json=asked).json()
        return client.get(f"/api/v1/answers/{first['id']}").json()

    with TestClient(create_app(settings)) as client:
        saved = ask(client, '渠道优势是什么')
        outcome['fail'] = True
        broken = ask(client, '渠道优势在哪里')
    assert [(row['status'], row['answer']) for row in snapshots] == [('running', '渠道优势')] * 2
    # 进度并进 stats，不盖掉登记时记下的模型和档位（再来一遍要用）。
    chosen = saved['stats']['llm']
    assert chosen['provider'] == settings.llm_provider
    assert all(row['stats']['llm'] == chosen for row in snapshots)
    assert all(row['stats']['progress'] == {'stage': 'writing'} for row in snapshots)
    assert saved['status'] == 'done' and saved['answer'] == '渠道优势来自订阅分发[1]。'
    assert 'progress' not in saved['stats'] and saved['stats']['write_s'] >= 0
    assert broken['status'] == 'error' and broken['answer'] == '' and 'progress' not in broken['stats']
    assert broken['stats']['llm'] == chosen


def test_running_progress_says_which_step_and_is_cleared_afterwards(conn, settings, model):
    """挑原文的几步没有半截稿子可看，只写走到哪一步；做完、出错都清掉。"""
    identity = _article(conn, 'steps')
    seen = []

    def look(reply):
        def replied(text):
            row = conn.execute('SELECT status, answer, stats FROM llm_answers ORDER BY id DESC LIMIT 1').fetchone()
            conn.commit()
            seen.append((row['status'], row['answer'], row['stats']['progress']))
            if isinstance(reply, Exception):
                raise reply
            return reply(text) if callable(reply) else reply
        return replied

    model.arrange, model.recheck = look(model.arrange), look(model.recheck)
    params = {'article': identity, 'source': 'fangwei-mp'}
    with TestClient(create_app(settings)) as client:
        first = client.post('/api/v1/ask', json={'question': '渠道优势', **params}).json()
        saved = client.get(f"/api/v1/answers/{first['id']}").json()
        model.arrange = look(LLMError('合成模型故障'))
        second = client.post('/api/v1/ask', json={'question': '渠道优势在哪里', **params}).json()
        broken = client.get(f"/api/v1/answers/{second['id']}").json()
    assert seen == [('running', '', {'stage': stage}) for stage in ('arranging', 'checking', 'arranging')]
    assert saved['status'] == 'done' and 'progress' not in saved['stats'] and saved['stats']['write_s'] >= 0
    assert broken['status'] == 'error' and broken['answer'] == '' and 'progress' not in broken['stats']


def test_chosen_model_reaches_every_call_and_survives_retry(conn, settings, model):
    """选的模型和档位：每一步都用它；记进 stats.llm，出错后「再来一遍」还是这一份，不悄悄换回默认。"""
    identity = _article(conn, 'chosen')
    arrange, model.arrange = model.arrange, LLMError('合成模型故障')
    with TestClient(create_app(settings)) as client:
        first = client.post('/api/v1/ask', json={
            'question': '渠道优势', 'article': identity, 'source': 'fangwei-mp', 'model': 'deepseek', 'effort': 'high',
        }).json()
        failed = client.get(f"/api/v1/answers/{first['id']}").json()
        model.arrange = arrange
        retried = client.post(f"/ask/{first['id']}/retry", follow_redirects=False)
        done = client.get(f"/api/v1/answers/{first['id']}").json()
        page = client.get(f"/ask/{first['id']}").text
    assert first['llm'] == {'provider': 'deepseek', 'effort': 'high', 'label': 'DeepSeek · 高', 'effort_label': '高'}
    assert failed['status'] == 'error' and failed['llm'] == first['llm']
    assert retried.status_code == 303
    assert done['status'] == 'done' and done['llm'] == first['llm']
    assert done['stats']['llm'] == {'provider': 'deepseek', 'effort': 'high'}
    assert {(used.llm_provider, used.llm_effort) for _step, used in model.used} == {('deepseek', 'high')}
    assert model.steps() == ['expand', 'arrange', 'expand', 'arrange', 'recheck', 'repair']
    assert f'{arranging.NAME} · 思考强度高' in page


def _distinct(article, section, sentences=50):
    """每句带着不同的数：同一批句式拼出来的段落不会被当成同一段话的副本丢掉。"""
    return ''.join(f'第{article}篇第{section}节：订阅渠道优势来自分发效率{article * 1000 + section * 100 + k}。'
                   for k in range(sentences))


def test_fast_answer_reads_one_call_worth_and_offers_the_full_read(conn, settings, monkeypatch, model):
    """快答（depth=fast）：只取最相关的、一次读得完的段落，不分批读，也不从头再看一遍；页面上写着读了几段，
    点「读取全部后重新整理」按同一个问题、同一个范围全读（分批）。"""
    for index in range(60):
        _article(conn, f'many-{index}', chunks=[_distinct(index, 0), _distinct(index, 1)])
    purposes = []
    real_retrieve = ask_gather.retrieve

    def capture(*args, **kwargs):
        purposes.append(kwargs['purpose'])
        return real_retrieve(*args, **kwargs)

    monkeypatch.setattr(ask_gather, 'retrieve', capture)
    model.lead = '订阅渠道优势来自分发效率'
    with TestClient(create_app(settings)) as client:
        fast = client.post('/api/v1/ask', json={
            'question': '订阅渠道优势', 'source': 'fangwei-mp', 'model': 'deepseek', 'effort': 'high', 'depth': 'fast',
        }).json()
        saved = client.get(f"/api/v1/answers/{fast['id']}").json()
        page = client.get(f"/ask/{fast['id']}").text
        fast_steps, fast_purposes = model.steps(), list(purposes)
        form = page.split('<footer', 1)[1].split('<form action="/ask" method="post">', 1)[1].split('</form>', 1)[0]
        fields = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', form))
        posted = client.post('/ask', data={key: html.unescape(value) for key, value in fields.items()},
                             follow_redirects=False)
        full_id = int(posted.headers['location'].rsplit('/', 1)[1])
        full = client.get(f'/api/v1/answers/{full_id}').json()
        full_page = client.get(f'/ask/{full_id}').text
        wrong = client.post('/api/v1/ask', json={'question': '订阅渠道优势', 'depth': 'quick'})
    # 快答：一次挑好排好；交给模型的资料在一次请求的上限以内；档位是选的那一档。
    assert fast_purposes == ['display', 'fast'] and fast_steps == ['expand', 'arrange']
    assert len(model.text('arrange')) <= ask_module.SINGLE_CALL_CHARS + 2000
    assert {used.llm_effort for _step, used in model.used} == {'high'}
    assert saved['status'] == 'done' and saved['stats']['batches'] == 1 and 'read_all' not in saved['stats']
    assert 0 < len(saved['citations']) <= 40
    assert saved['stats']['llm'] == {'provider': 'deepseek', 'effort': 'high', 'depth': 'fast'}
    assert fast['llm']['label'] == saved['llm']['label'] == 'DeepSeek · 高 · 快答'
    assert f"本次只读取了最相关的 {len(saved['citations'])} 段。" in page and '读取全部后重新整理' in form
    # 读完全部再整理：同一个问题和范围，另起一条；资料多得多，分批读；自己选过的档位照旧。
    assert posted.status_code == 303 and full_id != fast['id']
    assert (fields['q'], fields['depth'], fields['llm'], fields['again']) == (
        '订阅渠道优势', 'full', 'deepseek:high', '1',
    )
    assert full['status'] == 'done' and full['question'] == '订阅渠道优势'
    assert full['scope']['source_ids'] == saved['scope']['source_ids'] == ['fangwei-mp']
    assert purposes[-1] == 'deep' and full['stats']['batches'] >= 2
    assert len(full['citations']) > len(saved['citations'])
    assert full['stats']['llm'] == {'provider': 'deepseek', 'effort': 'high'}
    assert full['llm']['label'] == 'DeepSeek · 高'
    steps = model.steps()[len(fast_steps):]
    assert steps == ['expand', *['read'] * full['stats']['batches'], 'arrange', 'recheck']
    assert '读取全部后重新整理' not in full_page and f"共读取 {len(full['citations'])} 段原文，来自 " in full_page
    assert wrong.status_code == 400 and 'fast' in wrong.text


def test_fast_answer_on_one_article_reads_it_whole_or_picks_by_the_question(conn, settings, model):
    """只问一篇的快答：短文整篇读（和全读一样，不给「读完全部再整理一遍」）；一次读不完的长文按问题挑段落，附章节目录。"""
    from researchlib import retrieval

    short = _article(conn, 'short', chunks=[_distinct(1, index, 10) for index in range(4)])
    chunks = [_distinct(2, index) for index in range(40)]
    long = _article(conn, 'long-fast', chunks=chunks)
    assert retrieval.FAST_ARTICLE_CHARS < sum(map(len, chunks)) <= retrieval.CHAR_BUDGET_ARTICLE
    model.lead = '订阅渠道优势来自分发效率'
    with TestClient(create_app(settings)) as client:
        answers = []
        for identity in (short, long):
            first = client.post('/api/v1/ask', json={'question': '订阅渠道优势', 'article': identity, 'depth': 'fast'})
            answers.append(client.get(f"/api/v1/answers/{first.json()['id']}").json())
        pages = [client.get(f"/ask/{item['id']}").text for item in answers]
    whole, picked = answers
    given = [text for step, _system, text in model.calls if step == 'arrange']
    assert whole['status'] == picked['status'] == 'done' and len(given) == 2 and 'read' not in model.steps()
    assert len(whole['citations']) == 4 and whole['stats']['read_all'] is True
    assert '读取全部后重新整理' not in pages[0]
    # 没选过档位的快答用低档，改成全读时换回全读的默认档。
    assert 'name="llm" value="grok:"' in pages[1] and 'name="depth" value="full"' in pages[1]
    assert 0 < len(picked['citations']) < 40 and 'read_all' not in picked['stats']
    assert picked['stats']['batches'] == 1 and len(given[1]) <= ask_module.SINGLE_CALL_CHARS + 2000
    assert '这篇的章节' in given[1] and '这篇的章节' not in given[0]
    assert '读取全部后重新整理' in pages[1] and f"只读取了最相关的 {len(picked['citations'])} 段" in pages[1]


def test_form_post_without_script_and_old_answers(conn, settings, model):
    """没脚本时换了模型、档位还是上一家的：按这一家的默认档。以前的回答没记档位，接口给 null，页面不写想得多深。"""
    identity = _article(conn, 'form')
    old = conn.execute(
        "INSERT INTO llm_answers (question, scope, answer, citations, model, status, terms, stats)"
        " VALUES ('旧问题', '{}', '旧回答', '[]', 'grok-4.7', 'done', '[]', '{}') RETURNING id"
    ).fetchone()['id']
    conn.commit()
    with TestClient(create_app(settings)) as client:
        form = {'q': '渠道优势', 'article': str(identity), 'model': 'deepseek', 'effort': 'xhigh'}
        posted = client.post('/ask', data=form)
        before = client.get(f'/api/v1/answers/{old}').json()
        page = client.get(f'/ask/{old}').text
    assert posted.status_code == 200
    row = conn.execute("SELECT stats FROM llm_answers WHERE question = '渠道优势'").fetchone()
    assert row['stats']['llm'] == {'provider': 'deepseek', 'effort': 'max'}
    assert before['llm'] is None
    meta = page.split('<p class="meta">', 1)[1].split('</p>', 1)[0]
    assert meta.endswith(' · grok-4.7') and '想得' not in meta


@pytest.mark.parametrize('failed_map', ['exception', 'cross_batch', 'uncited'])
def test_sidebar_long_summary_uses_original_deep_budget_and_batch_failure_report(conn, settings, model, failed_map):
    chunks = [(f'合成章节{index}：' + '订阅渠道优势与分发机制。' * 90) for index in range(80)]
    chunks[-1] += '合成文末唯一证据。'
    identity = _article(conn, 'long', chunks=chunks)
    assert sum(map(len, chunks)) > 60000
    seen_tail = []

    def read(body):
        if '合成文末唯一证据' in body:
            seen_tail.append(True)
        if '合成章节0：' in body:
            if failed_map == 'exception':
                raise LLMError('合成单批失败')
            return '[80] 订阅收入翻倍' if failed_map == 'cross_batch' else '订阅收入翻倍。'
        return f'[{arranging.numbers(body)[0]}] 订阅渠道优势'

    model.read, model.lead = read, '订阅渠道优势'
    with TestClient(create_app(settings)) as client:
        first = client.post('/api/v1/ask', json={
            'question': '订阅渠道优势从哪里来', 'article': identity,
        }).json()
        saved = client.get(f"/api/v1/answers/{first['id']}").json()
        page = client.get(f"/ask/{first['id']}").text
    assert saved['status'] == 'done' and len(saved['citations']) == 80
    assert saved['stats']['batches'] >= 2 and saved['stats']['failed_batches'] == [1]
    assert saved['citations'][0]['read_failed'] and '部分原文读取失败' in page
    assert model.steps().count('arrange') == 1
    given = model.text('arrange')
    assert 1 not in arranging.numbers(given) and '订阅收入翻倍' not in given
    assert seen_tail


def test_long_article_specific_question_without_evidence_does_not_start_a_job(conn, settings, monkeypatch, model):
    from researchlib import retrieval

    _article(conn, 'elsewhere', chunks=['unrelatedticker 是另一篇年度披露的经营指标。'])
    chunks = [f'经营要点 {n}。' + '渠道经营成本与门店管理。' * 90 for n in range(80)]
    identity = _article(conn, 'long-scope', chunks=chunks)
    assert sum(map(len, chunks)) > retrieval.CHAR_BUDGET_ARTICLE
    monkeypatch.setattr(retrieval, 'semantic_candidates', lambda conn, query, scope, rows, **kw: (rows, {}))
    with TestClient(create_app(settings)) as client:
        result = client.post('/api/v1/ask', json={'question': 'unrelatedticker', 'article': identity}).json()
    count = conn.execute('SELECT count(*) AS n FROM llm_answers').fetchone()['n']
    assert (len(result['citations']), count, model.calls) == (0, 0, [])
    assert result['id'] is None and '没有找到相关原文' in result['error']


def test_sidebar_long_input_and_supplied_history_have_original_single_turn_semantics(conn, settings, model):
    identity = _article(conn, 'input')
    question = '渠道\x00优势' + '甲' * 600
    with TestClient(create_app(settings)) as client:
        first = client.post('/api/v1/ask', json={
            'question': question, 'article': identity,
            'history': [{'role': 'assistant', 'content': '历史秘密标记不要作为证据'}],
        }).json()
        saved = client.get(f"/api/v1/answers/{first['id']}").json()
    assert len(saved['question']) == 500 and '\x00' not in saved['question']
    assert 'history' not in saved['scope']
    assert model.calls and all('历史秘密标记' not in system + text for _step, system, text in model.calls)


def test_sidebar_async_submission_uses_original_job_executor(conn, settings, monkeypatch, model):
    _article(conn, 'async')
    submitted = []

    def capture(*args, **kwargs):
        submitted.append((args, kwargs))

    def assert_submission(identity):
        args, kwargs = submitted[-1]
        assert args[0] is ask_module._run_tracked and args[-1] == identity
        # 主线尚无令牌列时 JSON 读取为 NULL；#224 的异步领取必须传入刚存储的同一令牌。
        token = conn.execute(
            "SELECT to_jsonb(a)->>'run_token' AS token FROM llm_answers a WHERE id=%s", (identity,),
        ).fetchone()['token']
        if token:
            assert kwargs == {'run_token': token}
        else:
            assert kwargs == {}
        return token

    monkeypatch.setattr(ask_module, '_inline', lambda: False)
    monkeypatch.setattr(ask_module._executor, 'submit', capture)
    monkeypatch.setattr(ask_module, '_active', set())
    with TestClient(create_app(settings)) as client:
        first = client.post('/api/v1/ask', json={'question': '渠道优势', 'source': 'fangwei-mp'}).json()
        assert first['status'] == 'running' and first['citations']
        assert len(submitted) == 1
        first_token = assert_submission(first['id'])
        conn.execute("UPDATE llm_answers SET status='error' WHERE id=%s", (first['id'],))
        conn.commit()
        # 还排在后台队列里（替身没跑它）：点「再来一遍」把状态改回 running，不再交第二份（审核 R3）。
        retried = client.post(f"/ask/{first['id']}/retry", follow_redirects=False)
        assert retried.status_code == 303 and len(submitted) == 1
        # 那一份做完了再出错、再点：才交一份新的。
        ask_module._active.discard(first['id'])
        conn.execute("UPDATE llm_answers SET status='error' WHERE id=%s", (first['id'],))
        conn.commit()
        retried = client.post(f"/ask/{first['id']}/retry", follow_redirects=False)
        assert retried.status_code == 303 and len(submitted) == 2
        retry_token = assert_submission(first['id'])
        if first_token:
            assert retry_token and retry_token != first_token


def test_queued_answer_is_not_expired_and_an_expired_one_does_not_run(conn, settings, monkeypatch, model):
    """排着队的不会被当成卡住；已经被标成出错的轮到时不再整合（审核 R3）。"""
    from researchlib.web.queries import expire_stale_answers

    _article(conn, 'queued')
    submitted = []
    monkeypatch.setattr(ask_module, '_inline', lambda: False)
    monkeypatch.setattr(ask_module._executor, 'submit', lambda *args, **kwargs: submitted.append(args))
    monkeypatch.setattr(ask_module, '_active', set())
    with TestClient(create_app(settings)) as client:
        first = client.post('/api/v1/ask', json={'question': '渠道优势', 'source': 'fangwei-mp'}).json()
    conn.execute(
        "UPDATE llm_answers SET updated_at = now() - interval '1 hour', answer = '过期草稿[1]',"
        " stats = stats || '{\"progress\":{\"stage\":\"writing\"}}'::jsonb WHERE id=%s", (first['id'],)
    )
    conn.commit()
    assert expire_stale_answers(conn) == 0
    assert conn.execute("SELECT status FROM llm_answers WHERE id=%s", (first['id'],)).fetchone()['status'] == 'running'
    # 不在这个进程的队列里（比如别的进程登记的、进程重启前的）：照旧标成出错。
    ask_module._active.discard(first['id'])
    assert expire_stale_answers(conn) == 1
    conn.commit()
    before = len(model.calls)
    ask_module._run_tracked(settings, first['id'])
    row = conn.execute("SELECT status, answer FROM llm_answers WHERE id=%s", (first['id'],)).fetchone()
    assert row['status'] == 'error' and row['answer'] == '' and len(model.calls) == before
    # 历史失败记录可能保留了半截回答，重新登记后，第一次轮询也不应读到旧正文。
    conn.execute("UPDATE llm_answers SET answer='旧版残稿',"
                 " stats = stats || '{\"progress\":{\"stage\":\"writing\"}}'::jsonb WHERE id=%s", (first['id'],))
    conn.commit()
    assert ask_module.retry(conn, settings, first['id'], run_inline=False)
    row = conn.execute('SELECT answer, stats FROM llm_answers WHERE id=%s', (first['id'],)).fetchone()
    assert row['answer'] == '' and 'progress' not in row['stats']


@pytest.mark.parametrize(('first_wait', 'retry_wait'), [(False, False), (True, True), (False, True), (True, False)])
def test_resubmitted_question_with_the_same_request_id_is_not_synthesized_twice(
    conn, settings, monkeypatch, model, first_wait, retry_wait,
):
    """页面没等到回应、带着同一个 request_id 重发：认出已经登记的那一条，不再登记、不再整合（审核 F2）。"""
    _article(conn, 'resend')
    submitted = []
    monkeypatch.setattr(ask_module, 'WAIT_SECONDS', 0)
    monkeypatch.setattr(ask_module, '_inline', lambda: False)
    monkeypatch.setattr(ask_module._executor, 'submit', lambda *args, **kwargs: submitted.append(args))
    monkeypatch.setattr(ask_module, '_active', set())
    body = {'question': '渠道优势', 'source': 'fangwei-mp', 'request_id': 'a1b2c3d4-e5f6-7788'}
    with TestClient(create_app(settings)) as client:
        first = client.post('/api/v1/ask', json={**body, 'wait': first_wait}).json()
        again = client.post('/api/v1/ask', json={**body, 'wait': retry_wait}).json()
        other = client.post('/api/v1/ask', json={**body, 'request_id': 'ffffeeee-0000-1111'}).json()
        bad = client.post('/api/v1/ask', json={**body, 'request_id': 'x'}).json()
    assert again['id'] == first['id'] and again['status'] == 'running'
    assert other['id'] != first['id'] and bad['id'] not in (first['id'], other['id'])
    assert len(submitted) == 3
    count = conn.execute(
        "SELECT count(*) AS n FROM llm_answers WHERE stats ->> 'request_id' = %s", (body['request_id'],)
    ).fetchone()['n']
    assert count == 1
    # 写完以后再重发，照样认得（编号留在 stats 里）。
    ask_module._active.discard(first['id'])
    ask_module._run_tracked(settings, first['id'])
    conn.commit()
    calls = len(model.calls)
    with TestClient(create_app(settings)) as client:
        late = client.post('/api/v1/ask', json={**body, 'wait': retry_wait}).json()
    assert late['id'] == first['id'] and late['status'] == 'done'
    assert late['answer'] and len(model.calls) == calls and len(submitted) == 3


def test_waiting_retries_arriving_together_register_one_job(conn, settings, monkeypatch, model):
    _article(conn, 'concurrent-resend')
    gate = Barrier(2)
    over_quota = ask_module.over_quota

    def enter_together(db, **kwargs):
        # 两个请求都已查过该编号，都还没拿到登记用的事务锁。
        gate.wait(timeout=10)
        return over_quota(db, **kwargs)

    submitted = []
    monkeypatch.setattr(ask_module, 'over_quota', enter_together)
    monkeypatch.setattr(ask_module, 'WAIT_SECONDS', 0)
    monkeypatch.setattr(ask_module, '_inline', lambda: False)
    monkeypatch.setattr(ask_module, '_active', set())
    monkeypatch.setattr(ask_module._executor, 'submit', lambda *args, **kwargs: submitted.append(args))
    body = {'question': '渠道优势', 'source': 'fangwei-mp', 'request_id': 'same-waiting-call', 'wait': True}
    with TestClient(create_app(settings)) as client, ThreadPoolExecutor(max_workers=2) as workers:
        pending = [workers.submit(client.post, '/api/v1/ask', json=body) for _ in range(2)]
        answers = [request.result(timeout=20).json() for request in pending]
    assert answers[0]['id'] == answers[1]['id']
    assert all(answer['status'] == 'running' and answer['question'] == body['question'] for answer in answers)
    assert len(submitted) == 1 and model.calls == []
