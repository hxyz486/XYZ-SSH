"""Group checks that can be answered within the current SFTP session."""
import re

from case_business import enrich_business
from case_contacts import enrich_contacts
from case_history import enrich_history
from case_operations import enrich_operations
from case_team import enrich_team
from case_video import enrich_video
from case_web import enrich_web
from engine import progress

MEDIA = '站点与工作台'
EARLY = (('应用版本与服务日志', enrich_team), ('网站配置', enrich_web),
         ('存储与版本历史', enrich_history), ('服务日志与出库记录', enrich_operations),
         (MEDIA, enrich_video))
LATE = (('数据库业务记录', enrich_business), ('数据表与备份', enrich_contacts))


def checks(reader, late=False):
    tree, report = reader.t, reader.r
    entries = LATE if late else EARLY
    if not reader.deep:
        entries = () if late else (EARLY[0], EARLY[1], EARLY[3], EARLY[4])
    for group, parser in entries:
        tree.check()
        start = len(report['questions'])
        if reader.deep:
            progress('只读核对 · '+group)
        try:
            parser(tree, report)
        except Exception as exc:
            reader.warn(group, exc)
        finally:
            # Only include supported checks with actual results. Keep incomplete
            # but useful observations separate from independently verified ones.
            batch = []
            for q in report['questions'][start:]:
                if q.get('a') in ('', None, '未确认'):
                    continue
                key = re.match(r'^(?:第\s*|Web\s*)([0-9]+)(?:\s*题)?\s*·\s*', q['q'])
                if key:
                    q['number'] = int(key[1])
                pending = '候选' in q['a'] or '尚未核实' in q['a']
                if pending or q.get('status') == '待核实':
                    q['status']='待复核'
                else:
                    q.setdefault('status','已核实')
                if group == MEDIA and '提交账号' in q['q']:
                    q['sensitive'] = True
                batch.append(q)
            report['questions'][start:] = batch
