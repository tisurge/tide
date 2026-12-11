"""Render a delivery once, without reading state or making another tool call."""


def _background_notice(result, english):
    refill_job = result.get('refill') or {}
    todo_job = result.get('todoRefresh') or {}
    refill_active = refill_job.get('status') in ('queued', 'running')
    todo_active = todo_job.get('status') in ('queued', 'running')
    if refill_active and refill_job.get('stage') == 'cooldown':
        return ('Background refresh is waiting to retry.' if english else '后台刷新正在等待下一次重试。')
    if refill_job.get('status') == 'queued':
        remaining, target = result.get('remaining'), refill_job.get('target')
        if isinstance(remaining, int) and isinstance(target, int):
            return (f'Background refresh is queued ({remaining} unread in reserve, target {target}).' if english
                    else f'后台刷新已排队（当前待读余量 {remaining} 条，目标 {target} 条）。')
        return 'Background refresh is queued.' if english else '后台刷新已排队。'
    if refill_active:
        remaining = result.get('remaining')
        target = refill_job.get('target')
        if refill_job.get('refreshOnly'):
            if english:
                return (f'Background refresh is updating recommendations from recent sessions ({remaining} unread in reserve).'
                        if isinstance(remaining, int) else
                        'Background refresh is updating recommendations from recent sessions.')
            return (f'后台正在结合近期新会话刷新推荐（当前待读余量 {remaining} 条）。'
                    if isinstance(remaining, int) else
                    '后台正在结合近期新会话刷新推荐。')
        cold_start = bool(result.get('coldStart'))
        waited = bool(result.get('waitedForStock'))
        if cold_start:
            if english:
                if remaining == 0 and isinstance(target, int):
                    return f'Initial cold start is complete. Background refresh is building your local reserve (target {target}); subsequent /tide calls will return instantly from cache once stocked.'
                if isinstance(remaining, int) and isinstance(target, int):
                    return f'Initial cold start is complete. Your local reserve is warming up ({remaining} unread in reserve, target {target}); subsequent /tide calls will return quickly from cache.'
                return 'Initial cold start is complete. Background refresh is building your local reserve so subsequent /tide calls return instantly.'
            if remaining == 0 and isinstance(target, int):
                return f'首次冷启动已完成，后台正在为你预存本地推荐池（目标 {target} 条）；补齐后后续 /tide 将直接从本地缓存秒出，无需再次等待。'
            if isinstance(remaining, int) and isinstance(target, int):
                return f'首次冷启动已完成，本地推荐池正在预热（当前待读余量 {remaining} 条，目标 {target} 条），后续 /tide 将直接从缓存快速返回。'
            return '首次冷启动已完成，后台正在预存本地推荐池；补齐后后续 /tide 将直接秒出。'
        if waited and isinstance(remaining, int) and remaining < 10 and isinstance(target, int):
            if english:
                return f'Background refresh is still warming your local reserve ({remaining} unread in reserve, target {target}); once stocked, subsequent /tide calls will return instantly.'
            return f'后台正在继续预热本地推荐池（当前待读余量 {remaining} 条，目标 {target} 条）；待缓存充足后，后续 /tide 会直接秒出。'
        if english:
            if isinstance(remaining, int) and isinstance(target, int):
                return f'Background refresh is preparing more recommendations ({remaining} unread in reserve, target {target}).'
            if isinstance(remaining, int):
                return f'Background refresh is preparing more recommendations ({remaining} unread in reserve).'
            return 'Background refresh is preparing more recommendations.'
        if isinstance(remaining, int) and isinstance(target, int):
            return f'后台正在继续补充新推荐（当前待读余量 {remaining} 条，目标 {target} 条）。'
        if isinstance(remaining, int):
            return f'后台正在继续补充新推荐（当前待读余量 {remaining} 条）。'
        return '后台正在继续补充新推荐。'
    if todo_job.get('status') == 'queued':
        return 'Task refresh is queued.' if english else '待办同步已排队。'
    if todo_active:
        return 'Background refresh is updating open tasks.' if english else '后台正在同步最新待办事项。'
    return None


def warmup_summary(result, localized=False):
    english = not localized or result.get('language') == 'en'
    status = result.get('status')
    available = result.get('available', 0)
    ready_target = result.get('readyTarget', 10)
    stock_target = result.get('stockTarget', 100)
    bg = bool(result.get('backgroundRunning'))
    refill = result.get('refill') or {}
    if status in ('ready', 'warming', 'timeout') and (refill.get('status') == 'queued' or refill.get('stage') == 'cooldown'):
        notice = _background_notice(result, english)
        return (f'{available}/{ready_target} initial recommendations ready. {notice}'
                if english else f'首批推荐已就绪 {available}/{ready_target} 条。{notice}')
    if status == 'ready':
        if bg:
            return (f'Initial recommendations ready ({available} prepared now). Background refresh is continuing toward {stock_target} recommendations.'
                    if english else
                    f'已准备好首批 {available} 条个性化推荐，后台正在继续补充至 {stock_target} 条。')
        return (f'Recommendations are ready ({available} unread in reserve).'
                if english else
                f'已有 {available} 条待读个性化推荐就绪。')
    if status == 'warming':
        return (f'Background warmup started ({available}/{ready_target} initial recommendations ready; target {stock_target}).'
                if english else
                f'已启动后台推荐预热（首批进度 {available}/{ready_target} 条，目标 {stock_target} 条）。')
    if status == 'skipped':
        return ('Initial recommendation warmup skipped until a model CLI login or API key is available; Tide will prepare recommendations on first /tide.'
                if english else
                '暂未检测到可用的模型 CLI 环境或 API 密钥，已跳过预热；登录或配置后首次调用 /tide 将自动准备推荐。')
    if status == 'timeout':
        if bg:
            return (f'Foreground warmup timed out at {available}/{ready_target} ready; background refresh is still running toward {stock_target}.'
                    if english else
                    f'前台预热等待已超时（当前已就绪 {available}/{ready_target} 条），后台仍在继续补充至 {stock_target} 条。')
        return (f'Foreground warmup timed out at {available}/{ready_target} recommendations.'
                if english else
                f'前台预热等待已超时（当前已就绪 {available}/{ready_target} 条）。')
    err = (result.get('refill') or {}).get('error')
    if err:
        from tide.app.localization import text
        err = text(err, 'en' if english else 'zh-CN')
    if bg:
        return (f'Foreground warmup ended at {available}/{ready_target} ready; background refresh is still running toward {stock_target}.'
                if english else
                f'前台预热等待结束（当前已就绪 {available}/{ready_target} 条），后台仍在继续补充至 {stock_target} 条。')
    if english:
        return f'Initial warmup stopped at {available}/{ready_target} recommendations.' + (f' {err}' if err else '')
    return f'初始推荐预热停在 {available}/{ready_target} 条。' + (f'{err}' if err else '')


def status_summary(status):
    available = status.get('available', 0)
    capacity = status.get('capacity', 100)
    refill = status.get('refill') or {}
    state = refill.get('status', 'idle')
    stage = refill.get('stage')
    stage_part = f' (stage: {stage})' if stage and state in ('queued', 'running') else ''
    return f'{available}/{capacity} unread recommendations ready; background refresh is {state}{stage_part}.'


def _format_card_section(number, badge, presentation):
    raw = str(presentation or '').strip()
    kicker = f'> {number} · {badge}'
    first, sep, rest = raw.partition('\n\n')
    if (first.startswith('**') and first.endswith('**') and len(first) > 4
            and '\n' not in first and '**' not in first[2:-2]):
        heading = f'### {first[2:-2].strip()}'
        body = f'{heading}\n\n{rest}' if sep else heading
    else:
        body = raw
    return f'{kicker}\n\n{body}' if body else kicker


def display_result(result):
    from tide.recommendation.reading.card_presentation import card_display, card_type_label
    cards = result.get('cards', [])
    english = result.get('language') == 'en'
    lang = 'en' if english else 'zh-CN'
    sections = []
    choices = []
    for number, card in enumerate(cards, 1):
        badge = card_type_label(card, lang)
        presentation_text = card.get('presentation')
        if not presentation_text and card.get('title'):
            presentation_text = card_display(card)
        sections.append(_format_card_section(number, badge, presentation_text or ''))
        choices.append({'number': number, 'id': card.get('id', ''),
                        'action': 'start' if card.get('kind') in ('task', 'todo') else 'get'})
    if not cards:
        refill = result.get('refill', {})
        status = refill.get('status', 'idle')
        if result.get('waitStatus') == 'timeout':
            notice = _background_notice(result, english)
            sections.append(('Timed out waiting for the first cards.' if english else '等待首批卡片已超时。')
                            + (' ' + notice if notice else ''))
        elif result.get('waitStatus') == 'finished' and result.get('waitThreshold'):
            target, available = result['waitThreshold'], result['waitAvailable']
            sections.append(f'Preparation stopped with {available}/{target} cards ready; the cold-start threshold was not reached.' if english else f'本次准备已停止，可用卡片 {available}/{target} 张，尚未达到冷启动展示门槛。')
        elif result.get('reused'):
            sections.append('这次交付没有可展示的有效卡片。')
        elif status == 'queued' or refill.get('stage') == 'cooldown':
            sections.append(_background_notice(result, english))
        elif status == 'running':
            sections.append('当前没有未展示的有效卡片，后台正在准备；本次先不等待。')
        elif status == 'disabled':
            sections.append('当前没有未展示的有效卡片，本次未启动后台准备。')
        elif status in ('failed', 'partial'):
            sections.append('当前没有未展示的有效卡片，后台准备尚未完成。')
        else:
            sections.append('当前没有未展示的有效卡片。')
    if english and not cards:
        from tide.app.localization import text
        sections=[text(x,'en') for x in sections]
    # Preserve actionable failures, without feeding PID/heartbeat/model-call logs
    # back into the host. Full diagnostics stay available through status.
    for key, label in (('refill', '后台准备'), ('todoRefresh', '待办更新')):
        job = result.get(key, {})
        if job.get('status') == 'queued' and job.get('previousError'):
            from tide.app.localization import text
            previous = text(job['previousError'], lang)
            sections.append(f'Previous refresh failed: {previous}' if english else f'上次刷新失败：{previous}')
        if job.get('status') in ('failed', 'partial'):
            from tide.app.localization import text
            message = job.get('error') or next(iter(job.get('analysisErrors') or []), None)
            if message:
                message = text(message, 'en' if english else 'zh-CN')
            elif english:
                message = 'Preparation is incomplete.' + (' The displayed cards remain available.' if cards else '')
            else:
                message = '准备尚未完成。' + ('已展示的卡片仍可查看。' if cards else '')
            sections.append(('Background '+('refill' if key=='refill' else 'todo update')+': ' if english else label+'：')+message)
    if cards:
        invitation = ('Reply with the number that interests you to explore it together. Invoke Tide again for another batch.' if english
                      else '回复感兴趣的序号，我们可以继续聊；想换一批，再调用 Tide。')
        notice = _background_notice(result, english)
        sections.append(f'{notice}\n\n{invitation}' if notice else invitation)
    return {'display': '\n\n---\n\n'.join(sections), 'choices': choices,
            'requestId': result.get('requestId', '')}
