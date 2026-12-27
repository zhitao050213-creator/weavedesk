from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import uuid
from pathlib import Path
import links
import paths
import store
from app.services.agent_defaults import DEFAULT_AGENT_MODELS, VALID_EFFORTS
from app.services.shared import _raw_dir_for_project, _write_json_atomic


IDEA_PREFIX_RE = re.compile(
    r'^(?:我(?:想|要|打算|准备|计划|希望|有个新想法|有一个想法|想做|想写|想开发|想建|想搞|想研究|想学|想整理)?|'
    r'帮我(?:做|写|开发|建|设计|规划|研究|整理|搞)?|'
    r'请(?:帮我)?(?:做|写|开发|建|设计|规划|研究|整理)?|'
    r'关于|针对|做一个|写一个|开发一个|构建一个|建一个|一个|一款|一套)+'
)

IDEA_TEMPLATE_RULES = [
    ('毕业论文', ('论文', '开题', '毕设', '文献综述', '实验章节', '答辩', '期刊', '投稿', '科研')),
    ('软件开发', ('软件', 'app', '网站', '网页', '插件', '程序', '工具', '系统', '代码', '开发', '客户端', 'api', '脚本')),
    ('数据分析', ('数据', '分析', '统计', '图表', '实验参数', '模型评估', '回归', '指标', '复盘')),
    ('产品设计', ('产品', 'prd', '原型', '交互', '界面', 'ui', 'ux', '用户体验', '需求文档')),
    ('深度调研', ('调研', '竞品', '对比', '行业', '报告', '评测', '分析一下', '市场')),
    ('长文创作', ('书', '小说', '长文', '公众号', '专栏', '文章', '故事', '剧本', '大纲')),
    ('学习备考', ('学习', '备考', '考试', '考研', '复习', '背单词', '课程', '刷题', '笔记')),
    ('会议跟进', ('会议', '纪要', '跟进', '排期', '周报', 'okr', '任务分配', '协作')),
]


def distill_idea_summary(idea_text: str) -> dict:
    """Distill a user's free-form idea into a concise project title, template, and kickoff plan."""
    raw = re.sub(r'\s+', ' ', (idea_text or '').strip())
    if not raw:
        raise ValueError('请先输入你的新想法')

    # Pick first clause and strip conversational lead-ins
    first_clause = re.split(r'[。！？!?；;\n]', raw)[0].strip()
    cleaned = IDEA_PREFIX_RE.sub('', first_clause).strip(' ：:，,、的了呢吧啊呀')
    if len(cleaned) < 2:
        cleaned = first_clause.strip(' ：:，,、') or raw

    # Trim trailing filler phrases and keep title crisp (4~14 chars)
    cleaned = re.sub(r'(?:的想法|的方案|的项目|的计划|怎么样|可以吗|行不行|怎么实现|怎么做)$', '', cleaned).strip()
    if len(cleaned) > 14:
        sub = re.split(r'[，,、和与并用来让可以]', cleaned)[0].strip()
        title = sub[:14] if len(sub) >= 4 else cleaned[:14]
    else:
        title = cleaned or '新想法项目'
    title = title.strip(' ：:，,、的') or '新想法项目'

    low = raw.lower()
    template = '通用研究'
    for tpl_name, keywords in IDEA_TEMPLATE_RULES:
        if any(k in low for k in keywords):
            template = tpl_name
            break

    plan_by_tpl = {
        '软件开发': ('明确核心场景与 MVP 最小闭环边界', '拆解首版界面与底层接口，拉出独立开发分支'),
        '毕业论文': ('锁定研究问题、核心资料与实验方案口径', '整理文献大纲并登记首条实验方案决定'),
        '数据分析': ('统一数据源清洗口径与核心评价指标', '跑通首轮基线统计并沉淀参数对照记录'),
        '产品设计': ('确认核心目标用户与第一版交互草图', '梳理核心用户路径并拍板产品定位'),
        '深度调研': ('确定调研维度与对比样本清单', '收集一手资料并汇总结构化对比结论'),
        '长文创作': ('锁定全篇核心论点、结构大纲与风格口径', '先完成第一章试写并把核心设定记入决策账本'),
        '学习备考': ('盘点知识盲区清单与阶段复习节奏', '按专题拆解子项目并建立高频复盘记忆'),
        '会议跟进': ('对齐参与方目标、决议清单与时间节点', '把已拍板事项写入重要决策并跟踪阻塞项'),
        '通用研究': ('拆解该想法的关键前提与第一阶段目标', '补充参考资料并明确下一步可执行动作'),
    }
    blocker, next_todo = plan_by_tpl.get(template, plan_by_tpl['通用研究'])

    return {
        'title': title,
        'template': template,
        'blocker': blocker,
        'next_todo': next_todo,
    }


def _slugify(name: str) -> str:
    slug = re.sub(r'[^a-zA-Z0-9\u4e00-\u9fff]+', '-', (name or '').strip()).strip('-').lower()
    return slug or 'project'


def _default_resources_for(root: Path) -> list[dict]:
    candidates = [
        ('README.md', '项目总览 README'),
        ('AGENTS.md', '协作与记忆规则 AGENTS'),
        ('memory/README.md', '记忆引擎说明 V0.5'),
        ('harness/README.md', '多 Agent 调度层说明'),
        ('app/README.md', '图形界面层说明'),
    ]
    found = []
    for rel, label in candidates:
        p = root / rel
        if p.is_file():
            found.append({'path': rel, 'label': label, 'checked': True})
    if not found and root.is_dir():
        for child in sorted(root.iterdir()):
            if child.is_file() and not child.name.startswith('.') and child.suffix.lower() in {'.md', '.txt', '.json', '.py'}:
                found.append({'path': child.name, 'label': child.name, 'checked': True})
                if len(found) >= 4:
                    break
    return found


class ProjectsMixin:
    def _discover_window_subprojects(self, main_proj: dict) -> list[dict]:
        """Auto-discover existing numbered window_tags (01..09) from local SQLite as sub-projects."""
        raw_dir, conn = self._open_memory(main_proj)
        if conn is None:
            return []
        tags = []
        try:
            rows = conn.execute(
                """
                SELECT window_tag, COUNT(*) AS cnt
                FROM turns
                WHERE category = 'normal' AND session_id != 'ui-user-decisions'
                GROUP BY window_tag
                ORDER BY window_tag ASC
                """
            ).fetchall()
            for r in rows:
                wt = (r['window_tag'] or '').strip()
                m = re.match(r'^(\d{2})(.+)$', wt)
                if m and m.group(1) != '00':
                    tags.append((m.group(1), m.group(2).strip(), wt))
        except sqlite3.OperationalError:
            pass
        finally:
            conn.close()

        defaults_meta = {
            '01': ('产品与竞品', '梳理竞品形态与差异化', '沉淀 V0.1 交互验收清单'),
            '02': ('系统架构', '跨模块接口边界与状态迁移', '对齐 app/ 与 harness/ 协议'),
            '03': ('记忆工程', '热温冷粒计算与检索优化', '持续打磨口语去噪与多端同步'),
            '04': ('多 Agent 调度', 'Mac 原型迁入 harness/ 目录', '接通 Codex / Antigravity / DSH 实时执行'),
            '05': ('毕业论文流', '论文 6 阶段模板与旧稿防过期', '验证方法稿 stale 联动提醒'),
            '06': ('工程与验收', 'Windows 并发与回归门禁', '维持全量自动化测试全绿'),
            '07': ('开发学习', '按需随用随学', '记录 Git/架构实操笔记'),
        }
        now_iso = dt.datetime.now().isoformat(timespec='seconds')
        subs = []
        for code, short_name, wt in tags:
            label, blocker, todo = defaults_meta.get(code, (short_name, '', ''))
            subs.append(
                {
                    'id': f"{main_proj['id']}-sub-{code}",
                    'parent_id': main_proj['id'],
                    'code': code,
                    'name': f'{code} {label}',
                    'window_tag': wt,
                    'root': main_proj['root'],
                    'data_dir': main_proj['data_dir'],
                    'template': main_proj.get('template', '软件开发'),
                    'status': 'active',
                    'active_agent': main_proj.get('active_agent') or 'Antigravity',
                    'active_model': main_proj.get('active_model') or DEFAULT_AGENT_MODELS['Antigravity'][0],
                    'reasoning_effort': main_proj.get('reasoning_effort') or 'medium',
                    'blocker': blocker,
                    'next_todo': todo,
                    'resources': main_proj.get('resources') or [],
                    'created_at': now_iso,
                }
            )
        return subs

    def _subproject_window_tags(self, state: dict, main_project: dict) -> set[str]:
        """Return window_tags owned by direct sub-projects sharing the same data_dir."""
        main_id = main_project.get('id') or ''
        if not main_id or main_project.get('parent_id'):
            return set()
        main_dd = str(Path(main_project['data_dir']).resolve()).lower()
        tags: set[str] = set()
        for p in state.get('projects') or []:
            if p.get('parent_id') != main_id:
                continue
            wt = (p.get('window_tag') or '').strip()
            if not wt:
                continue
            sub_dd = str(Path(p.get('data_dir') or main_project['data_dir']).resolve()).lower()
            if sub_dd == main_dd:
                tags.add(wt)
        return tags

    def _project_window_scope(self, state: dict, project: dict) -> tuple[str, tuple[str, ...]]:
        """Return SQL WHERE fragment & params isolating a project's own conversation stream (Plan A)."""
        if project.get('parent_id'):
            wt = (project.get('window_tag') or '').strip()
            if wt:
                return 'window_tag = ?', (wt,)
            return '', ()
        sub_tags = sorted(self._subproject_window_tags(state, project))
        if sub_tags:
            placeholders = ','.join('?' for _ in sub_tags)
            return f'window_tag NOT IN ({placeholders})', tuple(sub_tags)
        return '', ()

    def _assert_session_owner(self, project: dict, session_id: str) -> None:
        sid = (session_id or '').strip()
        if not sid:
            return
        if any(ch in sid for ch in ('/', '\\', ':', '\x00')):
            raise ValueError('会话编号无效')

        # An archive may already exist even if indexing failed. Never sync the
        # index here: callers also run this check inside the archive lock.
        raw_dir = _raw_dir_for_project(project)
        raw_file = raw_dir / f'{sid}.json'
        tags = set()
        try:
            rows = json.loads(raw_file.read_text(encoding='utf-8'))
            if not isinstance(rows, dict):
                raise ValueError('会话原件格式无效')
            if rows:
                tags.add(store.infer_window_tag(rows, session_id=sid))
        except FileNotFoundError:
            pass
        except (ValueError, TypeError, IndexError, KeyError, AttributeError) as exc:
            raise ValueError('无法核实会话原件的窗口归属') from exc

        db = paths.db_path_for(raw_dir)
        if db.is_file():
            conn = sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)
            try:
                for table in ('sessions', 'turns'):
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                        tags.update(row[0] for row in conn.execute(
                            f'SELECT DISTINCT window_tag FROM {table} WHERE session_id = ?', (sid,)
                        ))
            finally:
                conn.close()
        if not tags:
            return

        own_tag = (project.get('window_tag') or '').strip()
        if project.get('parent_id') and own_tag:
            allowed = tags == {own_tag}
        else:
            # Main windows retain unassigned legacy sessions. Include tagged
            # projects outside the immediate family sharing this same store.
            directory = raw_dir.parent.resolve()
            allowed = all(
                (other.get('window_tag') or '').strip() not in tags
                for other in self._load_state()['projects']
                if other.get('id') != project.get('id')
                and Path(other.get('data_dir') or directory).resolve() == directory
            )
        if not allowed:
            raise ValueError('该会话属于其他窗口，请切换到所属窗口或新建对话')

    def _new_workspace(self, name: str) -> Path:
        root = self.data_dir / 'workspaces' / f'{_slugify(name)[:40]}-{uuid.uuid4().hex[:10]}'
        root.mkdir(parents=True)
        return root.resolve()

    @staticmethod
    def _project_engine(state, payload, parent=None):
        source = parent or next((p for p in state['projects'] if p['id'] == 'weavedesk'), {})
        agent = (payload.get('active_agent') or source.get('active_agent') or 'Antigravity').strip()
        if agent not in DEFAULT_AGENT_MODELS:
            agent = 'Antigravity'
        if source.get('active_agent') != agent:
            source = {}
        model = (payload.get('active_model') or source.get('active_model') or DEFAULT_AGENT_MODELS[agent][0]).strip()
        effort = str(payload.get('reasoning_effort', source.get('reasoning_effort', '')) or '').strip().lower()
        return agent, model, effort if effort in VALID_EFFORTS else ''

    def create_project(self, payload: dict) -> dict:
        name = (payload.get('name') or '').strip()
        if not name:
            raise ValueError('项目名称不能为空')
        state = self._load_state()

        parent_id = (payload.get('parent_id') or '').strip()
        parent_proj = None
        if parent_id:
            parent_proj = next((p for p in state['projects'] if p['id'] == parent_id and not p.get('parent_id')), None)
            if parent_proj is None:
                raise ValueError(f'找不到所属主项目：{parent_id}')

        code = (payload.get('code') or '').strip()
        if parent_proj and not code:
            existing_subs = [p for p in state['projects'] if p.get('parent_id') == parent_id]
            code = f'{len(existing_subs) + 1:02d}'

        raw_root = (payload.get('root') or '').strip()
        if raw_root:
            proj_root = Path(raw_root).expanduser().resolve()
        elif parent_proj:
            proj_root = Path(parent_proj['root']).resolve()
        else:
            proj_root = self._new_workspace(name)

        raw_data = (payload.get('data_dir') or '').strip()
        if raw_data:
            proj_data = Path(raw_data).expanduser().resolve()
        elif parent_proj:
            proj_data = Path(parent_proj['data_dir']).resolve()
        else:
            proj_data = proj_root / '.local-memory'

        display_name = name
        if parent_proj and code and not name.startswith(code):
            display_name = f'{code} {name}'

        window_tag = (payload.get('window_tag') or '').strip()
        if parent_proj and not window_tag:
            window_tag = f'{code}{name}' if code and not name.startswith(code) else name

        base_id = f"{parent_id}-sub-{_slugify(code or name)}" if parent_proj else _slugify(name)
        existing_ids = {p['id'] for p in state['projects']}
        pid = base_id
        suffix = 2
        while pid in existing_ids:
            pid = f'{base_id}-{suffix}'
            suffix += 1

        status = payload.get('status', 'active')
        if status not in ('active', 'paused'):
            status = 'active'

        active_agent, active_model, effort = self._project_engine(state, payload, parent_proj)

        proj = {
            'id': pid,
            'parent_id': parent_id,
            'code': code,
            'window_tag': window_tag,
            'name': display_name,
            'root': str(proj_root),
            'data_dir': str(proj_data),
            'template': (payload.get('template') or (parent_proj.get('template') if parent_proj else '通用研究')).strip(),
            'status': status,
            'active_agent': active_agent,
            'active_model': active_model,
            'reasoning_effort': effort,
            'blocker': (payload.get('blocker') or '').strip(),
            'next_todo': (payload.get('next_todo') or '').strip(),
            'resources': (parent_proj.get('resources') if parent_proj else _default_resources_for(proj_root)),
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
        }
        state['projects'].append(proj)
        self._save_state(state)
        return proj

    def draft_project_from_idea(self, payload: dict) -> dict:
        idea = (payload.get('idea') or '').strip()
        if len(idea) < 2:
            raise ValueError('请多写几个字描述你的新想法')
        return distill_idea_summary(idea)

    def create_project_from_idea(self, payload: dict) -> dict:
        """Create an idea project and archive the confirmed plan with the original idea."""
        distilled = self.draft_project_from_idea(payload)
        idea = payload['idea'].strip()
        title = (payload.get('title') or distilled['title']).strip() or distilled['title']
        template = (payload.get('template') or distilled['template']).strip() or distilled['template']
        blocker = payload.get('blocker', distilled['blocker']).strip()
        next_todo = payload.get('next_todo', distilled['next_todo']).strip()
        distilled.update(
            title=title,
            template=template,
            blocker=blocker,
            next_todo=next_todo,
            reply=(
                f"已确认创建项目「{title}」。\n\n"
                f"• 项目方向：{template}\n"
                f"• 当前卡点：{blocker or '暂无'}\n"
                f"• 下一步待办：{next_todo or '暂无'}"
            ),
        )
        state = self._load_state()
        agent, model, effort = self._project_engine(state, payload)
        base_id = _slugify(title)
        existing_ids = {p['id'] for p in state['projects']}
        pid = base_id
        suffix = 2
        while pid in existing_ids:
            pid = f'{base_id}-{suffix}'
            suffix += 1

        # Store brand-new idea project's isolated memory safely under .local-memory/projects/<pid>
        proj_data = (self.data_dir / 'projects' / pid).resolve()
        selected_root = (payload.get('root') or '').strip()
        proj_root = Path(selected_root).expanduser().resolve() if selected_root else self._new_workspace(title)
        raw_dir = proj_data / 'raw'
        raw_dir.mkdir(parents=True, exist_ok=True)

        now_utc = dt.datetime.now(dt.timezone.utc)
        t1 = now_utc.strftime('%Y-%m-%dT%H:%M:%SZ')
        t2 = (now_utc + dt.timedelta(seconds=2)).strftime('%Y-%m-%dT%H:%M:%SZ')
        session_rows = {
            '1': [t1, '用户', idea],
            '2': [t2, '助手', distilled['reply']],
        }
        raw_file = raw_dir / 'agy-idea-kickoff.json'
        _write_json_atomic(raw_file, session_rows)
        links.build(raw_file, session_rows)
        store.sync_index(raw_dir)

        proj = {
            'id': pid,
            'parent_id': '',
            'code': '00',
            'window_tag': '',
            'name': title,
            'root': str(proj_root),
            'data_dir': str(proj_data),
            'template': distilled['template'],
            'status': 'active',
            'active_agent': agent,
            'active_model': model,
            'reasoning_effort': effort,
            'blocker': distilled['blocker'],
            'next_todo': distilled['next_todo'],
            'resources': [],
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
        }
        state['projects'].append(proj)
        self._save_state(state)

        return {
            'project': proj,
            'distilled': distilled,
            'session_id': 'agy-idea-kickoff',
            'turn_uid': 'agy-idea-kickoff#1',
        }

    def update_project(self, project_id: str, payload: dict) -> dict:
        state, proj = self._find_project(project_id)
        if 'name' in payload and str(payload['name']).strip():
            proj['name'] = str(payload['name']).strip()
        if 'status' in payload and payload['status'] in ('active', 'paused'):
            proj['status'] = payload['status']
        if 'active_agent' in payload and str(payload['active_agent']).strip() in DEFAULT_AGENT_MODELS:
            proj['active_agent'] = str(payload['active_agent']).strip()
        if 'active_model' in payload and str(payload['active_model']).strip():
            proj['active_model'] = str(payload['active_model']).strip()
        if 'reasoning_effort' in payload:
            raw_eff = str(payload['reasoning_effort'] or '').strip().lower()
            if raw_eff == '' or raw_eff in VALID_EFFORTS:
                proj['reasoning_effort'] = raw_eff
        if 'blocker' in payload:
            proj['blocker'] = str(payload['blocker'] or '').strip()
        if 'next_todo' in payload:
            proj['next_todo'] = str(payload['next_todo'] or '').strip()
        if 'resources' in payload and isinstance(payload['resources'], list):
            cleaned = []
            for item in payload['resources']:
                if not isinstance(item, dict):
                    continue
                p = str(item.get('path') or '').replace('\\', '/').strip()
                if not p:
                    continue
                cleaned.append(
                    {
                        'path': p,
                        'label': str(item.get('label') or Path(p).name).strip(),
                        'checked': bool(item.get('checked', True)),
                    }
                )
            proj['resources'] = cleaned
        proj['updated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        self._save_state(state)
        return proj
