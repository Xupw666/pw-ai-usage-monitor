"""Local Codex activity coverage. Parses observable events; never executes source text.

The activity register is separate from immutable agent work records. A final
answer is an excerpt, not a verified outcome. Failed structured submissions may
be recovered verbatim after an explicit storage-error receipt, with provenance.
"""
from __future__ import annotations
import ast
import html
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from .core import atomic, clock_labels, digest, encoded, now, parse_time, scrub, write_work


def configure(store, path, since):
    path = Path(path).expanduser().resolve()
    if not (path / 'sessions').is_dir(): raise ValueError('请选择包含sessions目录的Codex用户目录')
    parse_time(since)
    cfg = {'home': str(path), 'since': parse_time(since).isoformat(), 'enabled': True,
           'scope': 'sessions和archived_sessions；仅启用时间之后的可观察活动、用量与规范提交；不保存内部推理或完整聊天'}
    store.set('codex_observer', cfg)
    return cfg


def session_files(home):
    for name in ('sessions', 'archived_sessions'):
        folder = home / name
        if folder.is_dir():
            for path in sorted(folder.rglob('*.jsonl')):
                if not path.is_symlink() and path.resolve().is_relative_to(folder.resolve()): yield path


def titles(home):
    result = {}
    path = home / 'session_index.jsonl'
    if path.is_file():
        for line in path.open(encoding='utf-8'):
            try:
                v = json.loads(line)
                result[v.get('id', '')] = v.get('thread_name') or v.get('title') or ''
            except (ValueError, AttributeError): continue
    return result


def current_context(store, session_id=None, turn_id=None):
    from .folders import context_fields
    sid = session_id or os.environ.get('CODEX_THREAD_ID')
    if not sid: return {}
    result = {'session_id': sid, **context_fields()}
    if turn_id: result['turn_id'] = turn_id
    cfg = store.get('codex_observer', {})
    if not cfg.get('enabled'): return result
    # Resolve only this caller's known chat; never infer another chat from cwd.
    candidates = []
    for path in session_files(Path(cfg['home'])):
        if sid not in path.name: continue
        try:
            project_cwd = None; directories = {}; latest = None; stamp = ''; verified = False
            # Only parse small metadata/lifecycle rows. Long output and private
            # reasoning are neither interpreted nor copied into work records.
            with path.open('rb') as handle:
                for line in handle:
                    if not line.endswith(b'\n') or len(line) > 1024 * 1024: continue
                    if not re.search(rb'"type"\s*:\s*"(?:session_meta|event_msg|turn_context)"', line[:240]): continue
                    try: v = json.loads(line)
                    except ValueError: continue
                    p = v.get('payload') or {}
                    if not isinstance(p, dict): continue
                    if v.get('type') == 'session_meta':
                        if (p.get('id') or p.get('session_id')) != sid: break
                        verified = True
                        project_cwd = p.get('cwd')
                    if not verified: continue
                    if ((v.get('type') == 'event_msg' and p.get('type') == 'task_started') or v.get('type') == 'turn_context') and p.get('turn_id'):
                        latest = p['turn_id']
                        stamp = v.get('timestamp') or stamp
                        if v.get('type') == 'turn_context': directories[latest] = p.get('cwd')
            chosen = turn_id or latest
            if verified and (not turn_id or turn_id in directories or turn_id == latest):
                item = {'session_id': sid, **context_fields(project_cwd, directories.get(chosen))}
                if chosen: item['turn_id'] = chosen
                candidates.append((parse_time(stamp).timestamp() if stamp else 0, item))
        except OSError: pass
    if candidates: result.update(max(candidates, key=lambda pair: pair[0])[1])
    return result


def excerpt(value, limit=1000):
    if not isinstance(value, str): return ''
    # Avoid copying injected rule/environment blocks or credentials into a digest.
    value = re.sub(r'<(?:environment_context|permissions instructions|INSTRUCTIONS)\b[^>]*>.*?</(?:environment_context|permissions|INSTRUCTIONS)>', '', value, flags=re.S)
    if value.lstrip().startswith(('# AGENTS.md', '<environment_context>', '<send_user_message_question_reply>')): return ''
    value = scrub(value).strip()
    return value[:limit] + ('…（摘录，非完整聊天）' if len(value) > limit else '')


def message_text(p):
    return '\n'.join(x.get('text', '') for x in p.get('content', []) if isinstance(x, dict) and x.get('type') in ('input_text', 'output_text', 'text'))


def output_text(value):
    if isinstance(value, list): return '\n'.join(output_text(x) for x in value)
    if isinstance(value, dict): return output_text(value.get('text', value.get('output', '')))
    return str(value)


def submissions(arguments):
    """Only literal JSON/Python data in actual recorder commands; no eval/exec."""
    if not isinstance(arguments, str): return []
    candidates = [arguments]
    # exec's JavaScript wrapper commonly contains a JSON-escaped cmd string.
    for m in re.finditer(r'"(?:\\.|[^"\\])*"', arguments):
        try:
            value = json.loads(m.group())
            if isinstance(value, str) and ('pw-ai-usage-monitor' in value or 'record.py' in value): candidates.append(value)
        except ValueError: pass
    found = {}
    for cmd in candidates:
        if 'pw-ai-usage-monitor' not in cmd: continue
        if not (re.search(r'\b(?:append|begin|finish)\b.{0,40}--input', cmd) or re.search(r'(?:python\S*\s+.*record\.py|subprocess\.(?:run|call))', cmd)):
            continue
        for match in re.finditer(r"<<\s*['\"]?([A-Za-z_][A-Za-z_0-9]*)['\"]?[^\n]*\n(.*?)\n\1(?:\n|$)", cmd, re.S):
            payload = match.group(2).strip(); values = []
            try: values.append(json.loads(payload))
            except ValueError:
                try:
                    tree = ast.parse(payload)
                    for node in tree.body:
                        if isinstance(node, (ast.Assign, ast.AnnAssign)):
                            try: values.append(ast.literal_eval(node.value))
                            except (ValueError, TypeError, SyntaxError): pass
                except SyntaxError: pass
            for value in values:
                if isinstance(value, dict) and value.get('tool') == 'codex' and all(value.get(k) for k in ('id', 'work_id', 'title', 'project', 'stage')):
                    found[value['id']] = value
    return list(found.values())


def event_time(value, fallback):
    if isinstance(value, (int, float)) or isinstance(value, str) and value.isdigit():
        stamp = float(value)
        if stamp > 10**12: stamp /= 1000
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    try: return parse_time(value).isoformat()
    except (ValueError, TypeError): return parse_time(fallback).isoformat()


def read_activity(path, since, title_map):
    from .folders import context_fields, FIELDS
    sid = path.stem; current = None; context = {}; turns = {}; calls = {}; recoveries = []; source_kind = 'user'; parent = None
    def turn(ident, at):
        key = ident or 'observed-' + digest([sid, at])[:24]
        if key not in turns:
            turns[key] = {'schema': 1, 'id': 'act-' + digest([sid, key]), 'session_id': sid, 'turn_id': key, 'title': title_map.get(sid, '未命名Codex聊天'),
                'started_at': at, 'last_at': at, 'ended_at': None, 'state': 'observed', 'goal_excerpt': '', 'answer_excerpt': '', 'tool_calls': {},
                'submitted_record_ids': [], 'project_hint': context.get('cwd', ''),
                **context_fields(context.get('project_cwd'), context.get('cwd')),
                'source_kind': source_kind, 'parent_session_id': parent, 'source': str(path), 'provenance': 'local_session_events'}
        return turns[key]
    with path.open('rb') as f:
        for ordinal, line in enumerate(f):
            if not line.endswith(b'\n'): break
            if len(line) > 32 * 1024 * 1024:
                # Binary-rich response rows carry no turn lifecycle or token facts.
                if re.search(rb'"type"\s*:\s*"(?:response_item|compacted)"', line[:240]) or re.search(rb'"type"\s*:\s*"(?:response_item|compacted)"\s*}\s*$', line[-240:]): continue
                raise ValueError('超大非响应事件，待核查')
            obj = json.loads(line); p = obj.get('payload') or {}; typ = obj.get('type'); at = obj.get('timestamp')
            if not isinstance(p, dict): continue
            if typ == 'session_meta':
                sid = p.get('id') or p.get('session_id') or sid; context['project_cwd'] = p.get('cwd', '')
                src = p.get('source')
                if isinstance(src, dict) and src.get('subagent'):
                    source_kind = 'subagent'; sub = src['subagent']; info = sub.get('thread_spawn', {}) if isinstance(sub, dict) else {}
                    parent = info.get('parent_thread_id')
                    if isinstance(sub, dict) and sub.get('other') == 'guardian': source_kind = 'system_review'
            if typ == 'turn_context':
                if context.get('turn_id') != p.get('turn_id'): context.pop('cwd', None)
                context.update({k:p[k] for k in ('cwd', 'model', 'turn_id') if k in p}); current = p.get('turn_id') or current
                if current in turns:
                    turns[current].update(context_fields(context.get('project_cwd'), p.get('cwd')))
                    turns[current]['project_hint'] = p.get('cwd', '')
            if typ == 'event_msg' and p.get('type') == 'task_started':
                current = p.get('turn_id') or current
                if context.get('turn_id') != current: context.pop('cwd', None)
            if not at or parse_time(at) < since: continue
            if typ == 'event_msg' and p.get('type') in ('task_started', 'task_complete', 'turn_aborted'):
                ident = p.get('turn_id') or current
                if not ident: continue
                item = turn(ident, event_time(p.get('started_at'), at)); current = ident; item['last_at'] = at
                if p['type'] == 'task_started': item['state'] = 'running'
                else:
                    item['state'] = 'completed' if p['type'] == 'task_complete' else 'aborted'; item['ended_at'] = event_time(p.get('completed_at'), at)
                    if p.get('last_agent_message'): item['answer_excerpt'] = excerpt(p['last_agent_message'])
                continue
            if not current: continue
            if typ not in ('response_item', 'token_usage_record'): continue
            item = turn(current, at); item['last_at'] = at
            if typ == 'token_usage_record': continue
            if p.get('type') == 'message':
                if p.get('role') == 'user':
                    text = excerpt(message_text(p), 600)
                    if text: item['goal_excerpt'] = text
                elif p.get('role') == 'assistant' and p.get('phase') in ('final', 'final_answer'):
                    item['answer_excerpt'] = excerpt(message_text(p))
            elif p.get('type') in ('function_call', 'custom_tool_call'):
                name = str(p.get('name', 'unknown'))[:100]
                item['tool_calls'][name] = item['tool_calls'].get(name, 0) + 1
                args = p.get('arguments') or p.get('input') or ''
                if isinstance(args, str) and ('pw-ai-usage-monitor' in args or 'record.py' in args):
                    values = submissions(args)
                    if values: calls[p.get('call_id')] = (values, current, at, {k:item[k] for k in FIELDS})
            elif p.get('type') in ('function_call_output', 'custom_tool_call_output') and p.get('call_id') in calls:
                text = output_text(p.get('output', '')).replace('\\', '')
                # A cached old recorder may omit chat/turn fields. Match only
                # actual success receipts for the structured submission, then
                # later enforce its original record timestamp within this turn.
                values, submitted_turn, _, folder_fields = calls[p['call_id']]
                for receipt in re.findall(r'\{[^{}]*"recorded"\s*:\s*true[^{}]*\}', text):
                    try: saved = json.loads(receipt)
                    except ValueError: continue
                    if any(raw['id'] == saved.get('id') for raw in values):
                        observed = turns.get(submitted_turn)
                        if observed is not None and saved['id'] not in observed['submitted_record_ids']:
                            observed['submitted_record_ids'].append(saved['id'])
                if re.search(r'\[Errno (?:1|13)\] (?:Operation not permitted|Permission denied).*Pw-Ai Usage Monitor', text):
                    values, turn_id, submitted_at, folder_fields = calls[p['call_id']]
                    for value in values: recoveries.append((value, {'session_id': sid, 'turn_id': turn_id, **folder_fields}, submitted_at))
    return list(turns.values()), recoveries


def observe(store):
    cfg = store.get('codex_observer', {})
    if not cfg.get('enabled'): return {'enabled': False}
    home = Path(cfg['home']); since = parse_time(cfg['since']); name_map = titles(home)
    result = {'enabled': True, 'at': now(), 'scanned': 0, 'unchanged': 0, 'activities_updated': 0, 'recovered_submissions': 0, 'usage_added': 0, 'issues': []}
    from .collectors import codex
    for path in session_files(home):
        try:
            stat = path.stat()
            if stat.st_mtime < since.timestamp(): continue
            fp = encoded([6, stat.st_size, stat.st_mtime_ns])
            with store.connect() as c: old = c.execute('SELECT fingerprint FROM activity_scans WHERE path=?', (str(path),)).fetchone()
            if old and old[0] == fp: result['unchanged'] += 1; continue
            activities, recoveries = read_activity(path, since, name_map)
            result['scanned'] += 1
            # Recover only an exact structured submission with a matching storage
            # failure. Preserve original ID/content hash/time; never infer results.
            for raw, association, submitted_at in recoveries:
                before = len(store.facts('work'))
                try: write_work(store, raw, observed_at=submitted_at, provenance='recovered_agent_submission', context=association, export=False)
                except (ValueError, KeyError) as exc:
                    if '相同记录ID内容冲突' in str(exc):
                        existing = next((r['body'] for r in store.facts('work') if r['id'] == raw['id']), None)
                        if existing and existing['work_id'] == raw['work_id']:
                            correction = {**raw, 'id': raw['id'][:150] + ':recovered-' + digest(raw)[:12], 'revision_of': raw['id'], 'stage': 'correction'}
                            write_work(store, correction, observed_at=submitted_at, provenance='recovered_agent_submission', context=association, export=False)
                            result['recovered_submissions'] += int(len(store.facts('work')) > before)
                            continue
                    result['issues'].append({'source': str(path), 'record_id': raw.get('id'), 'reason': str(exc)[:180]}); continue
                result['recovered_submissions'] += int(len(store.facts('work')) > before)
            source = {'id': 'auto-' + digest(str(path))[:20], 'project': name_map.get(activities[0]['session_id'], '待归类') if activities else '待归类', 'category': '其他待分类'}
            internal = bool(activities and activities[0]['source_kind'] == 'system_review')
            if internal:
                excluded = store.get('excluded_usage_sessions', [])
                if activities[0]['session_id'] not in excluded:
                    store.set('excluded_usage_sessions', excluded + [activities[0]['session_id']])
            usage, _ = codex(path, source, store.config()['device_id']) if activities and not internal else ([], set())
            with store.connect() as c:
                c.execute('BEGIN IMMEDIATE')
                for item in activities:
                    c.execute('INSERT INTO activities VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body', (item['id'], encoded(item)))
                    result['activities_updated'] += 1
                for event in usage:
                    if parse_time(event['at']) >= since:
                        prior = c.execute("SELECT body FROM facts WHERE kind='usage' AND id=?", (event['id'],)).fetchone()
                        if prior:
                            if json.loads(prior[0])['usage'] != event['usage']: raise ValueError('相同请求Token冲突，未改写')
                        else: result['usage_added'] += int(store.insert('usage', event, c=c))
                if not any(e.get('source') == str(path) for e in result['issues']):
                    c.execute('INSERT INTO activity_scans VALUES(?,?) ON CONFLICT(path) DO UPDATE SET fingerprint=excluded.fingerprint', (str(path), fp))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            result['issues'].append({'source': str(path), 'reason': type(exc).__name__ + ': ' + str(exc)[:160]})
    # Do not silently claim coverage when the source disappears.
    if not (home / 'sessions').is_dir(): result['issues'].append({'source': str(home), 'reason': 'Codex来源目录不可读或不存在'})
    from .core import export_journals
    export_journals(store)
    store.set('last_observation', result)
    return result


def entries(store):
    from .folders import record_matches
    with store.connect() as c: acts = [json.loads(r[0]) for r in c.execute('SELECT body FROM activities ORDER BY json_extract(body,"$.started_at")')]
    records = [r['body'] for r in store.facts('work')]
    for item in acts:
        matches = [r for r in records if record_matches(r, item)]
        reports = [r for r in matches if r['stage'] != 'begin']
        item['record_ids'] = [r['id'] for r in matches]
        item['work_ids'] = sorted({r['work_id'] for r in matches})
        item['projects'] = sorted({r['project'] for r in matches})
        item['categories'] = sorted({r['category'] for r in matches})
        item['quality_missing'] = []
        if reports:
            for field in ('summary', 'result', 'verification', 'next_action'):
                if not any(r.get(field) for r in reports): item['quality_missing'].append(field)
            item['record_status'] = '已记录' if not item['quality_missing'] else '记录待完善'
        elif item['source_kind'] == 'system_review':
            item['record_status'] = '系统审批观察（不计作业）'
        elif item['source_kind'] == 'subagent':
            item['record_status'] = '协作活动已记录'
        elif item['state'] in ('completed', 'aborted'):
            item['record_status'] = '待补详细记录'
        else: item['record_status'] = '进行中/待收口'
    return acts


def overview(store):
    values = entries(store)
    status = Counter(r['record_status'] for r in values)
    return {'enabled': store.get('codex_observer', {}).get('enabled', False), 'turns': len(values), 'chats': len({r['session_id'] for r in values}),
            'user_chats': len({r['session_id'] for r in values if r['source_kind'] == 'user'}),
            'user_turns': sum(r['source_kind'] == 'user' for r in values), 'system_review_turns': sum(r['source_kind'] == 'system_review' for r in values), 'status_counts': dict(status),
            'last_scan': store.get('last_observation', {}), 'note': '活动已保存不等于结果通过验证；待补状态不补造结果。'}


def md(value):
    return html.escape(str(value or ''), quote=False).replace('|', '｜').replace('\r', '').replace('\n', '<br>')


def export_activity(store):
    from .folders import display_fields
    values = entries(store); groups = {}
    for item in values: groups.setdefault(item['session_id'], []).append(item)
    root = store.root / '记录查看'; root.mkdir(exist_ok=True)
    summary = ['# Pw-Ai Usage Monitor 记录总览', '', f'更新时间：{md(clock_labels(now()))}', '',
        '自动活动记录包含目标/答复摘录、工具调用次数、时间和轮次。答复摘录不是软件验证或人工验收。完整工作记录由Skill提交；写入失败的原始规范提交按来源补录。', '',
        f'用户聊天 {len({r["session_id"] for r in values if r["source_kind"] == "user"})} 个；用户轮次 {sum(r["source_kind"] == "user" for r in values)} 条。系统审批另列、不计作业及用量。邮件：{"暂停（只记录模式）" if store.get("record_only") else "按本机配置"}。', '',
        '[项目详细日志](../journals/00_项目日志索引.md) · [项目文件夹索引](../journals/01_项目文件夹索引.md) · [待补清单](待补清单.md)', '', '| 聊天 | 项目文件夹 | 类型 | 轮次 | 待补/待完善 |', '|---|---|---|---:|---:|']
    pending = ['# 待补清单', '', '活动有证据，但缺少完整规范工作记录或必要字段。不把答复摘录当作验收结果。', '', '| 聊天/轮次 | 状态 | 缺少字段 |', '|---|---|---|']
    jsonl = []
    for sid, rows in sorted(groups.items(), key=lambda pair: ({'user': 0, 'subagent': 1, 'system_review': 2}.get(pair[1][-1]['source_kind'], 3), pair[1][-1]['started_at'])):
        filename = sid + '.md'; title = rows[-1]['title']; target = '聊天记录/' + filename
        incomplete = sum(r['record_status'] in ('待补详细记录', '记录待完善') for r in rows)
        names = '、'.join(sorted({r.get('project_folder_name') or '未获取' for r in rows}))
        summary.append(f'| [{md(title)}]({quote(target)}) | {md(names)} | { {"user":"用户聊天", "subagent":"协作代理", "system_review":"系统审批（不计作业）"}.get(rows[-1]["source_kind"], rows[-1]["source_kind"]) } | {len(rows)} | {incomplete} |')
        text = ['# ' + md(title), '', '聊天ID：' + sid, '', '以下摘录来自可观察事件；不保存模型内部推理。', '']
        for item in rows:
            ident = item['turn_id']; jsonl.append(encoded(item))
            text += ['## ' + md(item['started_at']) + ' · ' + md(item['record_status']),
                '- 轮次ID：' + ident, '- 双时区：' + md(clock_labels(item['started_at'])), '- 原始状态：' + item['state'],
                '- 业务项目：' + md(item['projects'] or '待归类'), '- 分类：' + md(item['categories'] or ['其他待分类']),
                *['- ' + label + '：' + md(value) for label, value in display_fields(item)],
                '- 事项ID：' + md(item['work_ids']), '- 目标摘录：' + md(item['goal_excerpt'] or item['title']),
                '- 可观察工具调用次数：' + md(item['tool_calls']), '- 答复摘录（未代行验证）：' + md(item['answer_excerpt'] or '尚无最终答复'),
                '- 规范记录ID：' + md(item['record_ids']), '- 待完善字段：' + md(item['quality_missing']), '']
            if item['record_status'] in ('待补详细记录', '记录待完善'):
                pending.append(f'| [{md(title)} · {ident}]({quote(target)}) | {item["record_status"]} | {md(item["quality_missing"])} |')
        atomic(root / target, '\n'.join(text) + '\n')
    scan = store.get('last_observation', {})
    if scan.get('issues'):
        summary += ['', '## 采集异常（不能视为全覆盖）', '', md(scan['issues'])]
    atomic(root / '00_记录总览.md', '\n'.join(summary) + '\n')
    atomic(root / '待补清单.md', '\n'.join(pending) + '\n')
    atomic(root / '逐轮记录.jsonl', '\n'.join(jsonl) + ('\n' if jsonl else ''))
    return overview(store)
