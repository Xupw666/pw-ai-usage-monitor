"""Rebuildable usage projections. No model calls and no changes to source facts."""
from collections import defaultdict
import json
from .core import BEIJING, atomic, clock_labels, digest, encoded, now, parse_time, scrub

FIELDS = ('input_total_tokens', 'cache_read_tokens', 'cache_write_tokens',
          'output_total_tokens', 'reasoning_tokens', 'total_tokens')


def totals(events):
    # Unknown is not zero. Known subtotals remain available alongside missing counts.
    known = {k: sum(e['usage'][k] for e in events if e['usage'].get(k) is not None) for k in FIELDS}
    missing = {k: sum(e['usage'].get(k) is None for e in events) for k in FIELDS}
    return {'requests': len(events), 'known': known, 'missing': missing,
            'values': {k: known[k] if events and not missing[k] else None for k in FIELDS}}


def task_key(r):
    return digest([r['device_id'], r['tool'], r['project'], r['work_id']])[:24]


def record_turns(record, activities):
    """Observed submission wins over a stale stored turn; ambiguity is retained."""
    relevant = [a for a in activities if a['session_id'] == record.get('session_id')
                and a.get('source_kind') != 'system_review']
    submitted = [a for a in relevant if record['id'] in a.get('submitted_record_ids', [])
                 and parse_time(record['at']) >= parse_time(a['started_at'])
                 and (not a.get('ended_at') or parse_time(record['at']) <= parse_time(a['ended_at']))]
    if submitted:
        return {(a['session_id'], a['turn_id']) for a in submitted}
    in_time = [a for a in relevant if parse_time(record['at']) >= parse_time(a['started_at'])
               and a.get('ended_at') and parse_time(record['at']) <= parse_time(a['ended_at'])]
    if len(in_time) == 1:
        return {(in_time[0]['session_id'], in_time[0]['turn_id'])}
    if len(in_time) > 1:
        return set()
    if record.get('session_id') and record.get('turn_id'):
        matches = [a for a in relevant if a['turn_id'] == record['turn_id']]
        if matches and all(a.get('ended_at') and parse_time(record['at']) > parse_time(a['ended_at']) for a in matches):
            return set()  # Do not charge a later record to an already closed old turn.
        return {(record['session_id'], record['turn_id'])}
    return set()


def build(store, c=None):
    if c is None:
        with store.connect() as conn:
            return build(store, conn)
    facts = [(r['kind'], json.loads(r['body'])) for r in c.execute('SELECT kind,body FROM facts WHERE local=1 ORDER BY seq')]
    activities = [json.loads(r[0]) for r in c.execute('SELECT body FROM activities')]
    from .folders import project_record
    works = [project_record(r, activities) for kind, r in facts if kind == 'work']
    excluded = set(store.get('excluded_usage_sessions', [], c))
    groups = {}
    for kind, e in facts:
        if kind != 'usage' or (e['tool'] == 'codex' and e.get('session_id') in excluded):
            continue
        key = (e['device_id'], e['tool'], e.get('request_key', e['id']))
        old = groups.get(key)
        if old is None or (e['usage'].get('total_tokens') or 0) > (old['usage'].get('total_tokens') or 0):
            groups[key] = e
    detailed = {(e['device_id'], e['tool'], e['session_id']) for e in groups.values() if e['accounting'] == 'request'}
    usage = [e for e in groups.values() if e['accounting'] != 'cumulative_delta'
             or (e['device_id'], e['tool'], e['session_id']) not in detailed]
    links = defaultdict(set); grouped_work = defaultdict(list); record_links = {}
    for r in works:
        key = task_key(r); grouped_work[key].append(r)
        turns = record_turns(r, activities); record_links[r['id']] = turns
        for sid, tid in turns: links[(r['device_id'], r['tool'], sid, tid)].add(key)
    assigned = defaultdict(list); unassigned = []; allocations = []; daily = defaultdict(list)
    for e in usage:
        day = parse_time(e['at']).astimezone(BEIJING).date().isoformat()
        daily[(e['device_id'], day)].append(e)
        keys = links.get((e['device_id'], e['tool'], e.get('session_id'), e.get('turn_id')), set())
        # An initial cumulative sample may include old turns: never charge it to the current task.
        key = next(iter(keys)) if len(keys) == 1 and e['accounting'] == 'request' else None
        reason = 'assigned' if key else ('cumulative_scope_unknown' if e['accounting'] != 'request' else 'multiple_tasks_in_turn' if len(keys) > 1 else 'missing_task_link')
        if key: assigned[key].append(e)
        else: unassigned.append(e)
        allocations.append({'schema': 1, 'device_id': e['device_id'], 'tool': e['tool'], 'request_key': e['request_key'],
                            'session_id': e.get('session_id'), 'turn_id': e.get('turn_id'), 'at': e['at'],
                            'task_key': key, 'status': reason, 'model': e.get('model'), 'usage': e['usage']})
    as_of = now(); tasks = []; records = {}
    for key, rows in grouped_work.items():
        latest = max(rows, key=lambda r: parse_time(r['at'])); events = assigned[key]
        days = []
        for day in sorted({parse_time(e['at']).astimezone(BEIJING).date().isoformat() for e in events}):
            subset = [e for e in events if parse_time(e['at']).astimezone(BEIJING).date().isoformat() == day]
            denom = totals(daily[(latest['device_id'], day)])
            numerator = totals(subset)
            # Shares use observed known totals, never a guessed full-day total.
            n, d = numerator['known']['total_tokens'], denom['known']['total_tokens']
            days.append({'date': day, 'timezone': 'Asia/Shanghai', 'usage': numerator,
                         'device_day_known_total': d, 'device_day_missing_total_requests': denom['missing']['total_tokens'],
                         'share_of_observed_known_tokens_pct': round(n * 100 / d, 4) if d else None})
        task = {k: latest.get(k) for k in ('device_id', 'tool', 'project', 'work_id', 'title', 'category')}
        task.update(schema=1, task_key=key, as_of=as_of, device_name=store.get('config', {}, c).get('name', ''), models=sorted({e.get('model') or '未知' for e in events}),
                    project_folders=sorted({r.get('project_folder_path') for r in rows if r.get('project_folder_path')}),
                    usage=totals(events), days=days, coverage='observed_partial' if events else 'unavailable',
                    range_start=min((e['at'] for e in events), default=None), range_end=max((e['at'] for e in events), default=None),
                    note='仅已采集且可唯一归属的请求；不证明全部平台用量完整。缓存包含在输入中，推理包含在输出中。')
        tasks.append(task)
        for r in rows:
            turn_events = [e for e in events if (e.get('session_id'), e.get('turn_id')) in record_links[r['id']]]
            records[r['id']] = {'task': task, 'turn': totals(turn_events), 'turn_ids': sorted(t for _, t in record_links[r['id']]),
                                'note': '本轮为轮次范围快照；同轮多条开始/进度/结果不重复相加。任务累计截至统计时间。'}
    days = []
    for (device, day), events in sorted(daily.items()):
        unknown = [e for e in unassigned if e['device_id'] == device and parse_time(e['at']).astimezone(BEIJING).date().isoformat() == day]
        days.append({'device_id': device, 'date': day, 'timezone': 'Asia/Shanghai', 'usage': totals(events), 'unassigned': totals(unknown)})
    # A receiver has no access to another computer's session files. Keep the
    # latest signed source snapshot per device; never sum repeated snapshots.
    remote = {}
    for row in c.execute("SELECT body FROM facts WHERE kind='source' AND local=0"):
        source = json.loads(row[0]); report = source.get('usage_summary')
        if not isinstance(report, dict) or report.get('schema') != 1: continue
        device = source['device_id']
        if device not in remote or parse_time(report['as_of']) > parse_time(remote[device]['as_of']):
            remote[device] = report
    for report in remote.values():
        tasks.extend(report['tasks']); days.extend(report['days'])
    return {'schema': 1, 'as_of': as_of, 'tasks': sorted(tasks, key=lambda t: (t['device_id'], t['project'], t['work_id'])),
            'days': days, 'unassigned': totals(unassigned), 'allocations': allocations, 'records': records,
            'note': '程序统计，不调用模型。日占比分母是该设备北京时间当日已采集已知Token，非完整账单。'}


def counts(value, empty_zero=False):
    if empty_zero and not value['requests']: return '0（无未归属请求）'
    def val(k):
        n = value['values'][k]
        return f'{n:,}' if n is not None else f"不可获取/部分（已知 {value['known'][k]:,}）"
    return f"输入 {val('input_total_tokens')}（缓存命中 {val('cache_read_tokens')}）；输出 {val('output_total_tokens')}；合计 {val('total_tokens')}"


def task_markdown(task):
    from .activity import md
    labels = clock_labels(task['as_of'])
    return '\n'.join([
        f"**{md(task['title'])} · {md(task['project'])} / {md(task['work_id'])}**",
        f"- 设备：{md(task.get('device_name') or task['device_id'])}（{md(task['device_id'])}）；工具：{md(task['tool'])}；模型：{md('、'.join(task['models']) or '不可获取')}；类别：{md(task['category'])}",
        f"- 项目文件夹：{md('；'.join(task['project_folders']) or '未获取')}",
        '- 任务累计Token：' + counts(task['usage']),
        f"- 统计截止：北京时间 {md(labels['beijing'])} / 洛杉矶 {md(labels['los_angeles'])}；用量事件范围：{md(task['range_start'])} 至 {md(task['range_end'])}；覆盖：{'部分覆盖（仅已采集）' if task['usage']['requests'] else '不可获取/待采集'}",
        *[f"- 北京日期 {d['date']}：任务已知 {d['usage']['known']['total_tokens']:,} / 设备当日已知 {d['device_day_known_total']:,}；占比 {d['share_of_observed_known_tokens_pct'] if d['share_of_observed_known_tokens_pct'] is not None else '不可获取'}%（未知总量请求 {d['device_day_missing_total_requests']}）" for d in task['days']],
        '- 口径：缓存是输入的子集，推理是输出的子集，不另加；此处累计快照不能与其他记录快照相加。', ''])


def record_markdown(view, lightweight=False):
    if lightweight: view = scrub(view)
    return '- 本轮Token：' + counts(view['turn']) + '（同轮各日志共用快照，不相加）\n' + task_markdown(view['task']) + '\n'


def summary_markdown(report):
    from .activity import md
    text = '# 任务Token用量（程序汇总）\n\n' + report['note'] + '\n\n统计截止：' + report['as_of'] + '\n\n'
    day = parse_time(report['as_of']).astimezone(BEIJING).date().isoformat()
    text += f'## 任务一览 · 北京日期 {day}\n\n累计是该事项已采集用量；当日占比分母含未归属用量。不同设备分别计算，跨设备百分比不能相加。\n\n'
    text += '| 设备 | 项目 / 任务 | 类别 | 累计Token | 当日已知Token | 当日占比 |\n|---|---|---|---:|---:|---:|\n'
    for t in report['tasks']:
        d = next((d for d in t['days'] if d['date'] == day), None)
        total = t['usage']['values']['total_tokens']
        total_text = f'{total:,}' if total is not None else f"待采集/部分（已知 {t['usage']['known']['total_tokens']:,}）"
        amount = f"{d['usage']['known']['total_tokens']:,}" if d else '—'
        share = str(d['share_of_observed_known_tokens_pct']) + '%' if d and d['share_of_observed_known_tokens_pct'] is not None else '—'
        text += f"| {md(t.get('device_name') or t['device_id'])} | {md(t['project'])} / {md(t['title'])}（{md(t['work_id'])}） | {md(t['category'])} | {total_text} | {amount} | {share} |\n"
    for d in report['days']:
        if d['date'] != day: continue
        n, denominator = d['unassigned']['known']['total_tokens'], d['usage']['known']['total_tokens']
        share = f'{n * 100 / denominator:.4f}%' if denominator else '不可获取'
        text += f"| {md(d['device_id'])} | **未归属任务** | 待核对 | — | {n:,} | {share} |\n"
    text += '\n## 逐任务明细\n\n'
    for task in report['tasks']: text += task_markdown(task) + '\n'
    text += '## 未归属与当天总量\n\n'
    for d in report['days']:
        text += f"- {d['date']} / {d['device_id']}：当日已采集 {counts(d['usage'])}；其中未归属 {counts(d['unassigned'], True)}。\n"
    return text


def portable(report):
    return scrub({k: report[k] for k in ('schema', 'as_of', 'tasks', 'days', 'unassigned', 'note')})


def export(store, report):
    root = store.root / 'journals'
    atomic(root / '02_任务Token用量.md', summary_markdown(report))
    atomic(root / '任务用量.jsonl', ''.join(encoded(t) + '\n' for t in report['tasks']))
    atomic(root / '请求用量归属.jsonl', ''.join(encoded(a) + '\n' for a in report['allocations']))
