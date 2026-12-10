"""Evidence-based folder identity; never infer a project from the recorder cwd."""
from pathlib import PurePosixPath, PureWindowsPath
from .core import parse_time

FIELDS = ('project_folder_name', 'project_folder_path', 'project_folder_source',
          'working_directory', 'working_directory_source')


def absolute_path(value):
    if not isinstance(value, str) or not value or any(ord(x) < 32 for x in value):
        return None
    # Parse Windows paths on any host without resolving them on the local disk.
    path = PureWindowsPath(value) if PureWindowsPath(value).is_absolute() else PurePosixPath(value)
    return path if path.is_absolute() else None


def context_fields(project_cwd=None, working_cwd=None, working_source='codex.turn_context.cwd'):
    project = absolute_path(project_cwd)
    working = absolute_path(working_cwd)
    return {'project_folder_name': (project.name or project.anchor) if project else '',
            'project_folder_path': str(project) if project else '',
            'project_folder_source': 'codex.session_meta.cwd' if project else 'unavailable',
            'working_directory': str(working) if working else '',
            'working_directory_source': working_source if working else 'unavailable'}


def record_matches(record, activity):
    in_time = (parse_time(record['at']) >= parse_time(activity['started_at']) and
               (not activity.get('ended_at') or parse_time(record['at']) <= parse_time(activity['ended_at'])))
    if record['id'] in activity.get('submitted_record_ids', []) and in_time:
        return True
    if record.get('session_id') != activity['session_id']:
        return False
    if record.get('turn_id'):
        return record['turn_id'] == activity['turn_id']
    return in_time


def project_record(record, activities):
    """Add historical display metadata to a copy, never mutate stored facts."""
    if record.get('project_folder_path'):
        return dict(record)
    matches = [a for a in activities if record_matches(record, a)] if record.get('tool') == 'codex' else []
    known = [a for a in matches if a.get('project_folder_path')]
    paths = {a['project_folder_path'] for a in known}
    if len(paths) != 1:
        return {**context_fields(), **record}
    candidate = known[0]
    fields = {k: candidate.get(k, '') for k in FIELDS}
    fields['project_folder_source'] = 'historical_activity:' + fields['project_folder_source']
    directories = {a.get('working_directory') for a in known}
    if len(directories) > 1:
        fields['working_directory'] = ''
        fields['working_directory_source'] = 'unavailable'
    elif fields['working_directory']:
        fields['working_directory_source'] = 'historical_activity:' + fields['working_directory_source']
    return {**record, **fields}


def display_fields(record):
    return [('项目文件夹', record.get('project_folder_name') or '未获取'),
            ('项目文件夹路径', record.get('project_folder_path') or '未获取'),
            ('目录识别来源', record.get('project_folder_source') or 'unavailable'),
            ('本轮工作目录', record.get('working_directory') or '未获取'),
            ('工作目录来源', record.get('working_directory_source') or 'unavailable')]
