import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager, asynccontextmanager
from datetime import datetime
from pathlib import Path
from io import BytesIO
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import RedirectResponse, Response
from PIL import Image, UnidentifiedImageError
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

BASE = Path(__file__).resolve().parent
DB = os.getenv('DATABASE_PATH', 'data/vidaplay.db')
SECRET = os.getenv('SECRET_KEY', '')
templates = Jinja2Templates(directory=str(BASE.parent.parent / 'frontend' / 'templates'))
DEFAULT_COLORS = {'primary_color': '#c7f36b', 'sidebar_color': '#1e2b25', 'background_color': '#f5f7f2'}


def branding():
    with database() as db:
        values = {row['key']: row['value'] for row in db.execute("SELECT key,value FROM settings WHERE key IN ('primary_color','sidebar_color','background_color')")}
        has_logo = db.execute("SELECT 1 FROM settings WHERE key='logo'").fetchone() is not None
    return {**DEFAULT_COLORS, **values, 'has_logo': has_logo}


templates.env.globals['branding'] = branding
templates.env.globals['access_label'] = lambda u: 'Administrador' if u['is_admin'] else ('Líder de equipe' if u['is_leader'] else 'Membro')


@contextmanager
def database():
    connection = sqlite3.connect(DB, timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def password_hash(password):
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return salt + ':' + digest


def password_matches(password, encoded):
    salt, digest = encoded.split(':')
    candidate = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return hmac.compare_digest(candidate, digest)


def initialize():
    password = os.getenv('ADMIN_PASSWORD', '')
    if len(SECRET) < 32 or SECRET.startswith('SUBSTITUA'):
        raise RuntimeError('Configure SECRET_KEY com pelo menos 32 caracteres no .env.')
    if len(password) < 12 or password.startswith('SUBSTITUA'):
        raise RuntimeError('Configure ADMIN_PASSWORD com pelo menos 12 caracteres no .env.')
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    with database() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS teams(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS roles(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL,
          email TEXT UNIQUE, username TEXT UNIQUE, password TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0,
          team_id INTEGER REFERENCES teams(id));
        CREATE TABLE IF NOT EXISTS member_roles(user_id INTEGER REFERENCES users(id),
          role_id INTEGER REFERENCES roles(id), PRIMARY KEY(user_id, role_id));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, title TEXT NOT NULL,
          starts_at TEXT NOT NULL, team_id INTEGER NOT NULL REFERENCES teams(id));
        CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY,
          event_id INTEGER NOT NULL REFERENCES events(id), user_id INTEGER NOT NULL REFERENCES users(id),
          role_id INTEGER NOT NULL REFERENCES roles(id), status TEXT NOT NULL DEFAULT 'pending',
          reason TEXT NOT NULL DEFAULT '', UNIQUE(event_id, user_id), UNIQUE(event_id, role_id));
        CREATE TABLE IF NOT EXISTS unavailable(id INTEGER PRIMARY KEY,
          user_id INTEGER NOT NULL REFERENCES users(id), day TEXT NOT NULL, reason TEXT NOT NULL,
          UNIQUE(user_id, day));
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value BLOB NOT NULL);
        ''')
        # Preserve existing accounts and references while allowing missing emails.
        columns = db.execute('PRAGMA table_info(users)').fetchall()
        if any(c['name'] == 'email' and c['notnull'] for c in columns):
            db.execute('PRAGMA foreign_keys=OFF')
            db.executescript('''BEGIN;
              CREATE TABLE users_new(id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                email TEXT UNIQUE, username TEXT UNIQUE, password TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0, team_id INTEGER REFERENCES teams(id));
              INSERT INTO users_new(id,name,email,password,is_admin,team_id)
                SELECT id,name,email,password,is_admin,team_id FROM users;
              DROP TABLE users;
              ALTER TABLE users_new RENAME TO users;
              COMMIT;''')
            db.execute('PRAGMA foreign_keys=ON')
        if not any(c['name'] == 'is_leader' for c in db.execute('PRAGMA table_info(users)')):
            db.execute('ALTER TABLE users ADD COLUMN is_leader INTEGER NOT NULL DEFAULT 0')
        if not any(c['name'] == 'active' for c in db.execute('PRAGMA table_info(users)')):
            db.execute('ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1')
        if not any(c['name'] == 'default_slots' for c in db.execute('PRAGMA table_info(roles)')):
            db.execute('ALTER TABLE roles ADD COLUMN default_slots INTEGER NOT NULL DEFAULT 1')
            db.execute("UPDATE roles SET default_slots=3 WHERE name IN ('Câmera','Roteiro')")
        if not any(c['name'] == 'slot' for c in db.execute('PRAGMA table_info(assignments)')):
            db.execute('''CREATE TABLE assignments_new(id INTEGER PRIMARY KEY AUTOINCREMENT,
              event_id INTEGER NOT NULL REFERENCES events(id), user_id INTEGER NOT NULL REFERENCES users(id),
              role_id INTEGER NOT NULL REFERENCES roles(id), slot INTEGER NOT NULL DEFAULT 1,
              status TEXT NOT NULL DEFAULT 'pending', reason TEXT NOT NULL DEFAULT '',
              UNIQUE(event_id,user_id), UNIQUE(event_id,role_id,slot))''')
            db.execute('''INSERT INTO assignments_new(id,event_id,user_id,role_id,status,reason)
              SELECT id,event_id,user_id,role_id,status,reason FROM assignments''')
            db.execute('DROP TABLE assignments')
            db.execute('ALTER TABLE assignments_new RENAME TO assignments')
        if not db.execute("SELECT 1 FROM settings WHERE key='roles_seeded'").fetchone():
            for role in ['Câmera', 'Roteiro', 'Gráficos', 'Corte']:
                db.execute('INSERT OR IGNORE INTO roles(name,default_slots) VALUES(?,?)', (role, 3 if role in ('Câmera', 'Roteiro') else 1))
            db.execute("INSERT INTO settings(key,value) VALUES('roles_seeded','1')")
        if not db.execute('SELECT id FROM users WHERE is_admin=1 AND active=1').fetchone():
            db.execute('INSERT INTO users(name,email,password,is_admin) VALUES(?,?,?,1)',
                       (os.getenv('ADMIN_NAME', 'Administrador'), os.getenv('ADMIN_EMAIL', 'admin@vidaplay.local').strip().lower(), password_hash(password)))


@asynccontextmanager
async def lifespan(app):
    initialize()
    yield


app = FastAPI(title='VidaPlay • Escalas', lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=SECRET or 'unconfigured', session_cookie='vidaplay_session',
                   max_age=43200, same_site='lax', https_only=os.getenv('COOKIE_SECURE', 'false').lower() == 'true')
app.mount('/assets', StaticFiles(directory=str(BASE.parent.parent / 'frontend' / 'assets')), name='assets')


def current_user(request, admin=False):
    with database() as db:
        user = db.execute('SELECT * FROM users WHERE id=? AND active=1', (request.session.get('user_id'),)).fetchone()
    if not user:
        raise HTTPException(401, 'Entre na sua conta para continuar.')
    if admin and not user['is_admin']:
        raise HTTPException(403, 'Acesso exclusivo do administrador.')
    return user


def can_manage_event(user, event):
    return bool(user['is_admin'] or (user['is_leader'] and user['team_id'] == event['team_id']))


def manageable_member(user, member):
    return bool(user['is_admin'] or (user['is_leader'] and user['team_id'] == member['team_id']
                                    and not member['is_admin'] and not member['is_leader']))


def validate_profile(db, form):
    profile = str(form.get('profile', 'member'))
    if profile not in ('admin', 'leader', 'member'):
        raise ValueError('Selecione um perfil de acesso válido.')
    team_id = int(form['team_id']) if form.get('team_id') else None
    if team_id is None and profile != 'admin':
        raise ValueError('Selecione a equipe do membro ou líder.')
    if team_id is not None and not db.execute('SELECT 1 FROM teams WHERE id=?', (team_id,)).fetchone():
        raise ValueError('Equipe inválida.')
    return profile, team_id


async def checked_form(request):
    form = await request.form()
    if not hmac.compare_digest(str(form.get('csrf', '')), request.session.get('csrf', secrets.token_hex(32))):
        raise HTTPException(403, 'Sessão expirada. Atualize a página e tente novamente.')
    return form


def redirect(message='', error=False, path='/'):
    from urllib.parse import urlencode
    return RedirectResponse(path + '?' + urlencode({'message': message, 'error': int(error)}), status_code=303)


def required(form, key, limit=200):
    value = str(form.get(key, '')).strip()
    if not value or len(value) > limit:
        raise ValueError('Preencha os campos obrigatórios dentro do limite permitido.')
    return value


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/')
@app.get('/escalas')
@app.get('/escalas/nova')
@app.get('/equipes')
@app.get('/membros')
@app.get('/funcoes')
@app.get('/disponibilidade')
@app.get('/conta')
@app.get('/configuracoes')
@app.get('/escalas/{event_id}/editar')
def home(request: Request, event_id: int | None = None):
    request.session.setdefault('csrf', secrets.token_hex(32))
    if not request.session.get('user_id'):
        return templates.TemplateResponse(request=request, name='login.html', context={})
    try:
        user = current_user(request)
    except HTTPException as error:
        if error.status_code != 401:
            raise
        request.session.clear()
        request.session['csrf'] = secrets.token_hex(32)
        return templates.TemplateResponse(request=request, name='login.html', context={})
    page = '/escalas/editar' if event_id is not None else request.url.path
    if page in ('/equipes', '/funcoes', '/configuracoes') and not user['is_admin']:
        raise HTTPException(403, 'Acesso exclusivo do administrador.')
    if page == '/membros' and not (user['is_admin'] or user['is_leader']):
        raise HTTPException(403, 'Acesso exclusivo da liderança.')
    if page == '/escalas/nova' and not (user['is_admin'] or user['is_leader']):
        raise HTTPException(403, 'Acesso exclusivo da liderança.')
    titles = {
        '/': ('Visão geral', 'Cuide da equipe. Organize as escalas. Leve a mensagem mais longe.'),
        '/escalas': ('Escalas', 'Acompanhe as transmissões e as respostas da equipe.'),
        '/escalas/nova': ('Nova escala', 'Organize a próxima transmissão do Encontro Vida.'),
        '/equipes': ('Equipes', 'Organize os grupos que fazem cada transmissão acontecer.'),
        '/membros': ('Membros', 'Pessoas, equipes e talentos conectados ao mesmo propósito.'),
        '/funcoes': ('Funções', 'Defina as responsabilidades da sua equipe de transmissão.'),
        '/disponibilidade': ('Disponibilidade', 'Planeje os dias em que você poderá servir.'),
        '/conta': ('Minha conta', 'Gerencie sua senha e seus dados de acesso.'),
        '/configuracoes': ('Configurações', 'Personalize a identidade visual do VidaPlay conforme sua marca.'),
        '/escalas/editar': ('Editar escala', 'Atualize a transmissão e ajuste as pessoas de cada função.'),
    }
    editing = None
    choices = {}
    slot_counts = {}
    with database() as db:
        if event_id is not None:
            editing = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if not editing:
                raise HTTPException(404, 'Escala não encontrada.')
            if not can_manage_event(user, editing):
                raise HTTPException(403, 'Você não pode alterar esta escala.')
            for role in db.execute('SELECT * FROM roles'):
                highest = db.execute('SELECT COALESCE(MAX(slot),0) FROM assignments WHERE event_id=? AND role_id=?', (event_id, role['id'])).fetchone()[0]
                slot_counts[role['id']] = max(role['default_slots'], highest)
                choices[role['id']] = db.execute('''SELECT u.id,u.name FROM users u
                  JOIN member_roles mr ON mr.user_id=u.id WHERE u.team_id=? AND mr.role_id=? AND u.active=1 ORDER BY u.name''',
                  (editing['team_id'], role['id'])).fetchall()
        teams = db.execute('SELECT * FROM teams WHERE ?=1 OR id=? ORDER BY name', (user['is_admin'], user['team_id'])).fetchall()
        roles = db.execute('SELECT * FROM roles ORDER BY id').fetchall()
        members = db.execute('''SELECT u.id,u.name,u.email,u.username,u.is_admin,u.is_leader,u.team_id,t.name team,group_concat(r.name, ', ') functions
          FROM users u LEFT JOIN teams t ON t.id=u.team_id LEFT JOIN member_roles mr ON mr.user_id=u.id
          LEFT JOIN roles r ON r.id=mr.role_id WHERE u.active=1 AND (?=1 OR u.team_id=?)
          GROUP BY u.id ORDER BY u.name''', (user['is_admin'], user['team_id'])).fetchall() if user['is_admin'] or user['is_leader'] else []
        member_role_ids = {m['id']: [r[0] for r in db.execute('SELECT role_id FROM member_roles WHERE user_id=?', (m['id'],))] for m in members}
        events = db.execute('''SELECT e.*,t.name team FROM events e JOIN teams t ON t.id=e.team_id
          WHERE ?=1 OR (?=1 AND e.team_id=?) OR EXISTS(SELECT 1 FROM assignments a WHERE a.event_id=e.id AND a.user_id=?)
          ORDER BY e.starts_at DESC''', (user['is_admin'], user['is_leader'], user['team_id'], user['id'])).fetchall()
        schedules = []
        for event in events:
            assignments = db.execute('''SELECT a.*,u.name,r.name function FROM assignments a
              JOIN users u ON u.id=a.user_id JOIN roles r ON r.id=a.role_id WHERE event_id=? ORDER BY r.id,a.slot''', (event['id'],)).fetchall()
            schedules.append({'event': event, 'assignments': assignments, 'can_manage': can_manage_event(user, event)})
        absences = db.execute('''SELECT x.*,u.name FROM unavailable x JOIN users u ON u.id=x.user_id
          WHERE ?=1 OR (?=1 AND u.team_id=?) OR user_id=? ORDER BY day DESC''', (user['is_admin'], user['is_leader'], user['team_id'], user['id'])).fetchall()
    return templates.TemplateResponse(request=request, name='dashboard.html', context={
        'user': user, 'teams': teams, 'roles': roles, 'members': members, 'schedules': schedules,
        'page': page, 'title': titles[page][0], 'description': titles[page][1],
        'editing': editing, 'choices': choices,
        'member_role_ids': member_role_ids, 'manageable_member': manageable_member,
        'slot_counts': slot_counts,
        'absences': absences, 'message': request.query_params.get('message'), 'error': request.query_params.get('error') == '1'})


@app.post('/login')
async def login(request: Request):
    form = await checked_form(request)
    with database() as db:
        identifier = str(form.get('email', '')).strip().lower()
        user = db.execute('SELECT * FROM users WHERE active=1 AND (email=? OR username=?)', (identifier, identifier)).fetchone()
    if not user or not password_matches(str(form.get('password', '')), user['password']):
        return templates.TemplateResponse(request=request, name='login.html', context={'error': 'Usuário, e-mail ou senha inválidos.'}, status_code=400)
    request.session.clear()
    request.session.update(user_id=user['id'], csrf=secrets.token_hex(32))
    return redirect()


@app.post('/logout')
async def logout(request: Request):
    await checked_form(request)
    request.session.clear()
    return redirect()


@app.post('/admin/{action}')
async def admin_action(action: str, request: Request):
    user = current_user(request)
    if not user['is_admin'] and not (action in ('events', 'members') and user['is_leader']):
        raise HTTPException(403, 'Acesso exclusivo do administrador.')
    form = await checked_form(request)
    if action == 'members' and not user['is_admin']:
        if form.get('profile', 'member') != 'member' or str(form.get('team_id', '')) != str(user['team_id']):
            raise HTTPException(403, 'Líderes só podem cadastrar membros padrão na própria equipe.')
    destination = {'teams': '/equipes', 'roles': '/funcoes', 'members': '/membros', 'events': '/escalas/nova'}.get(action, '/')
    try:
        with database() as db:
            db.execute('BEGIN IMMEDIATE')
            if action in ('teams', 'roles'):
                table = 'teams' if action == 'teams' else 'roles'
                if action == 'roles':
                    quantity = int(form.get('default_slots', 1))
                    if not 1 <= quantity <= 10:
                        raise ValueError('Use de 1 a 10 pessoas por função.')
                    db.execute('INSERT INTO roles(name,default_slots) VALUES(?,?)', (required(form, 'name', 80), quantity))
                else:
                    db.execute(f'INSERT INTO {table}(name) VALUES(?)', (required(form, 'name', 80),))
            elif action == 'members':
                password = required(form, 'password', 200)
                if len(password) < 12:
                    raise ValueError('A senha deve ter pelo menos 12 caracteres.')
                email = str(form.get('email', '')).strip().lower() or None
                username = str(form.get('username', '')).strip().lower() or None
                if not email and not username:
                    raise ValueError('Informe um nome de usuário para cadastrar sem e-mail.')
                if username and not re.fullmatch(r'[a-z0-9_.-]{3,40}', username):
                    raise ValueError('O usuário deve ter de 3 a 40 caracteres: letras sem acento, números, ponto, hífen ou sublinhado.')
                if email and (len(email) > 200 or '@' not in email or '.' not in email.split('@')[-1]):
                    raise ValueError('Informe um e-mail válido.')
                role_ids = list(set(int(v) for v in form.getlist('roles')))
                profile, team_id = validate_profile(db, form)
                if not user['is_admin'] and (profile != 'member' or team_id != user['team_id']):
                    raise HTTPException(403, 'Líderes só podem cadastrar membros padrão na própria equipe.')
                if not role_ids and profile == 'member':
                    raise ValueError('Selecione ao menos uma função.')
                cursor = db.execute('INSERT INTO users(name,email,username,password,team_id,is_admin,is_leader) VALUES(?,?,?,?,?,?,?)',
                    (required(form, 'name', 100), email, username, password_hash(password), team_id, int(profile == 'admin'), int(profile == 'leader')))
                db.executemany('INSERT INTO member_roles(user_id,role_id) VALUES(?,?)', [(cursor.lastrowid, r) for r in role_ids])
            elif action == 'events':
                starts_at = datetime.fromisoformat(required(form, 'starts_at')).isoformat(timespec='minutes')
                team_id = int(form['team_id'])
                if not user['is_admin'] and team_id != user['team_id']:
                    raise HTTPException(403, 'Você só pode gerenciar escalas da sua equipe.')
                role_ids = list(set(int(v) for v in form.getlist('roles')))
                if not role_ids:
                    raise ValueError('Selecione as funções necessárias para a transmissão.')
                event_id = db.execute('INSERT INTO events(title,starts_at,team_id) VALUES(?,?,?)',
                    (required(form, 'title', 100), starts_at, team_id)).lastrowid
                candidates = {}
                slots = []
                for role_id in role_ids:
                    role = db.execute('SELECT * FROM roles WHERE id=?', (role_id,)).fetchone()
                    if not role:
                        raise ValueError('Função inválida.')
                    quantity = int(form.get(f'quantity_{role_id}', role['default_slots']))
                    if not 1 <= quantity <= 10:
                        raise ValueError('Selecione de 1 a 10 pessoas por função.')
                    slots.extend((role_id, slot) for slot in range(1, quantity + 1))
                    candidates[role_id] = db.execute('''SELECT u.id,COUNT(a.id) workload FROM users u
                      JOIN member_roles mr ON mr.user_id=u.id LEFT JOIN assignments a ON a.user_id=u.id
                      WHERE u.team_id=? AND mr.role_id=? AND u.active=1
                      AND NOT EXISTS(SELECT 1 FROM unavailable x WHERE x.user_id=u.id AND x.day=?)
                      AND NOT EXISTS(SELECT 1 FROM assignments a2 JOIN events e2 ON e2.id=a2.event_id
                        WHERE a2.user_id=u.id AND substr(e2.starts_at,1,10)=?)
                      GROUP BY u.id ORDER BY workload,u.id''', (team_id, role_id, starts_at[:10], starts_at[:10])).fetchall()
                # Find a complete matching so versatile members do not block specialized ones.
                matched = {}
                def assign(position, seen):
                    role_id = position[0]
                    for candidate in candidates[role_id]:
                        uid = candidate['id']
                        if uid in seen:
                            continue
                        seen.add(uid)
                        if uid not in matched or assign(matched[uid], seen):
                            matched[uid] = position
                            return True
                    return False
                for position in sorted(slots, key=lambda p: len(candidates[p[0]])):
                    if not assign(position, set()):
                        raise ValueError('Não há membros disponíveis suficientes para todas as funções. Revise a equipe, as funções e as indisponibilidades.')
                db.executemany('INSERT INTO assignments(event_id,user_id,role_id,slot) VALUES(?,?,?,?)',
                    [(event_id, uid, role, slot) for uid, (role, slot) in matched.items()])
            else:
                raise HTTPException(404)
        return redirect('Cadastro realizado com sucesso.' if action != 'events' else 'Escala gerada! Os membros já podem responder.', path='/escalas' if action == 'events' else destination)
    except (ValueError, KeyError) as error:
        return redirect(str(error) if isinstance(error, ValueError) else 'Confira os campos do formulário.', True, destination)
    except sqlite3.IntegrityError:
        return redirect('Registro duplicado ou equipe/função inválida. Confira os dados.', True, destination)


@app.post('/assignments/{assignment_id}/respond')
async def respond(assignment_id: int, request: Request):
    user = current_user(request)
    form = await checked_form(request)
    status = str(form.get('status', ''))
    reason = str(form.get('reason', '')).strip()
    if status not in ('confirmed', 'absent') or len(reason) > 1000 or (status == 'absent' and not reason):
        return redirect('Para informar ausência, escreva uma justificativa (até 1.000 caracteres).', True, '/escalas')
    with database() as db:
        result = db.execute('UPDATE assignments SET status=?,reason=? WHERE id=? AND user_id=?',
            (status, reason if status == 'absent' else '', assignment_id, user['id']))
        if not result.rowcount:
            raise HTTPException(403, 'Você só pode responder pela sua própria participação.')
    return redirect('Sua resposta foi registrada.', path='/escalas')


@app.post('/unavailable')
async def unavailable(request: Request):
    user = current_user(request)
    form = await checked_form(request)
    try:
        day = datetime.strptime(required(form, 'day'), '%Y-%m-%d').date().isoformat()
        reason = required(form, 'reason', 1000)
    except ValueError:
        return redirect('Informe uma data válida e o motivo (até 1.000 caracteres).', True, '/disponibilidade')
    with database() as db:
        db.execute('INSERT INTO unavailable(user_id,day,reason) VALUES(?,?,?) ON CONFLICT(user_id,day) DO UPDATE SET reason=excluded.reason',
                   (user['id'], day, reason))
        db.execute('''UPDATE assignments SET status='absent',reason=? WHERE user_id=? AND event_id IN
          (SELECT id FROM events WHERE substr(starts_at,1,10)=?)''', (reason, user['id'], day))
    return redirect('Indisponibilidade registrada. Participações nesse dia foram marcadas como ausência.', path='/disponibilidade')


@app.post('/unavailable/{absence_id}/delete')
async def delete_unavailable(absence_id: int, request: Request):
    user = current_user(request)
    await checked_form(request)
    with database() as db:
        db.execute('DELETE FROM unavailable WHERE id=? AND user_id=?', (absence_id, user['id']))
    return redirect('Indisponibilidade removida. Confirme sua presença nas escalas existentes, se necessário.', path='/disponibilidade')


@app.post('/password')
async def change_password(request: Request):
    user = current_user(request)
    form = await checked_form(request)
    password = str(form.get('password', ''))
    if not password_matches(str(form.get('current_password', '')), user['password']) or len(password) < 12 or len(password) > 200:
        return redirect('Confira a senha atual e use uma nova senha de 12 a 200 caracteres.', True, '/conta')
    with database() as db:
        db.execute('UPDATE users SET password=? WHERE id=?', (password_hash(password), user['id']))
    return redirect('Senha atualizada.', path='/conta')


@app.post('/admin/users/{user_id}/access')
async def update_access(user_id: int, request: Request):
    operator = current_user(request, admin=True)
    form = await checked_form(request)
    try:
        with database() as db:
            db.execute('BEGIN IMMEDIATE')
            target = db.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
            if not target:
                raise HTTPException(404, 'Usuário não encontrado.')
            profile, team_id = validate_profile(db, form)
            if not target['active']:
                raise ValueError('Usuário removido.')
            if target['is_admin'] and profile != 'admin' and db.execute('SELECT COUNT(*) FROM users WHERE is_admin=1 AND active=1').fetchone()[0] <= 1:
                raise ValueError('Mantenha pelo menos um administrador no sistema.')
            db.execute('UPDATE users SET is_admin=?,is_leader=?,team_id=? WHERE id=?',
                       (int(profile == 'admin'), int(profile == 'leader'), team_id, user_id))
        destination = '/' if user_id == operator['id'] and profile != 'admin' else '/membros'
        return redirect('Perfil de acesso atualizado.', path=destination)
    except (ValueError, KeyError):
        return redirect('Selecione um perfil e uma equipe válidos. O último administrador não pode perder o acesso administrativo.', True, '/membros')


@app.post('/escalas/{event_id}/editar')
async def edit_event(event_id: int, request: Request):
    user = current_user(request)
    form = await checked_form(request)
    destination = f'/escalas/{event_id}/editar'
    try:
        with database() as db:
            db.execute('BEGIN IMMEDIATE')
            event = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if not event:
                raise HTTPException(404, 'Escala não encontrada.')
            if not can_manage_event(user, event):
                raise HTTPException(403, 'Você só pode alterar escalas da sua equipe.')
            title = required(form, 'title', 100)
            starts_at = datetime.fromisoformat(required(form, 'starts_at')).isoformat(timespec='minutes')
            changed_time = starts_at != event['starts_at']
            existing = db.execute('SELECT * FROM assignments WHERE event_id=?', (event_id,)).fetchall()
            previous = {(a['role_id'], a['user_id']): a for a in existing}
            selected = []
            for role in db.execute('SELECT id FROM roles'):
                rid = role['id']
                values = form.getlist(f'member_{rid}')
                if len(values) > 10:
                    raise ValueError('Use até 10 pessoas por função.')
                for slot, value in enumerate(values, 1):
                    if not value:
                        continue
                    uid = int(value)
                    if not db.execute('''SELECT 1 FROM users u JOIN member_roles mr ON mr.user_id=u.id
                      WHERE u.id=? AND u.team_id=? AND mr.role_id=? AND u.active=1''', (uid, event['team_id'], rid)).fetchone():
                        raise ValueError('Escolha membros da equipe habilitados para cada função.')
                    if changed_time or (rid, uid) not in previous:
                        if db.execute('SELECT 1 FROM unavailable WHERE user_id=? AND day=?', (uid, starts_at[:10])).fetchone():
                            raise ValueError('Um dos membros está indisponível na data selecionada.')
                    if db.execute('''SELECT 1 FROM assignments a JOIN events e ON e.id=a.event_id
                      WHERE a.user_id=? AND e.id!=? AND substr(e.starts_at,1,10)=?''', (uid, event_id, starts_at[:10])).fetchone():
                        raise ValueError('Um dos membros já está escalado em outra transmissão nesse dia.')
                    selected.append((rid, uid, slot))
            if not selected or len({uid for _, uid, _ in selected}) != len(selected):
                raise ValueError('Selecione ao menos uma função e use uma pessoa diferente para cada função.')
            db.execute('DELETE FROM assignments WHERE event_id=?', (event_id,))
            for rid, uid, slot in selected:
                old = previous.get((rid, uid))
                status = old['status'] if old and not changed_time else 'pending'
                reason = old['reason'] if old and not changed_time else ''
                db.execute('INSERT INTO assignments(id,event_id,user_id,role_id,slot,status,reason) VALUES(?,?,?,?,?,?,?)',
                           (old['id'] if old else None, event_id, uid, rid, slot, status, reason))
            db.execute('UPDATE events SET title=?,starts_at=? WHERE id=?', (title, starts_at, event_id))
        return redirect('Escala atualizada. Mudanças de data ou horário exigem nova confirmação dos participantes.', path='/escalas')
    except (ValueError, KeyError) as error:
        return redirect(str(error) if isinstance(error, ValueError) else 'Confira os campos informados.', True, destination)
    except sqlite3.IntegrityError:
        return redirect('Confira os membros e funções selecionados.', True, destination)


@app.post('/members/{user_id}/roles')
async def edit_member_roles(user_id: int, request: Request):
    user = current_user(request)
    form = await checked_form(request)
    try:
        with database() as db:
            db.execute('BEGIN IMMEDIATE')
            target = db.execute('SELECT * FROM users WHERE id=? AND active=1', (user_id,)).fetchone()
            if not target:
                raise HTTPException(404, 'Membro não encontrado.')
            if not manageable_member(user, target):
                raise HTTPException(403, 'Você só pode gerenciar membros padrão da sua equipe.')
            role_ids = set(int(v) for v in form.getlist('roles'))
            valid_ids = {r[0] for r in db.execute('SELECT id FROM roles')}
            if not role_ids <= valid_ids or (not role_ids and not target['is_admin'] and not target['is_leader']):
                raise ValueError('Selecione ao menos uma função válida para o membro.')
            db.execute('DELETE FROM member_roles WHERE user_id=?', (user_id,))
            db.executemany('INSERT INTO member_roles(user_id,role_id) VALUES(?,?)', [(user_id, r) for r in role_ids])
        return redirect('Funções do membro atualizadas. As escalas existentes foram preservadas.', path='/membros')
    except ValueError:
        return redirect('Selecione funções válidas. Membros precisam de ao menos uma função.', True, '/membros')


@app.post('/members/{user_id}/remove')
async def remove_member(user_id: int, request: Request):
    user = current_user(request)
    await checked_form(request)
    try:
        with database() as db:
            db.execute('BEGIN IMMEDIATE')
            target = db.execute('SELECT * FROM users WHERE id=? AND active=1', (user_id,)).fetchone()
            if not target:
                raise HTTPException(404, 'Membro não encontrado.')
            if not manageable_member(user, target):
                raise HTTPException(403, 'Você só pode remover membros padrão da sua equipe.')
            if target['id'] == user['id']:
                raise ValueError('Você não pode remover seu próprio acesso.')
            if target['is_admin'] and db.execute('SELECT COUNT(*) FROM users WHERE is_admin=1 AND active=1').fetchone()[0] <= 1:
                raise ValueError('Mantenha pelo menos um administrador ativo.')
            db.execute('UPDATE users SET active=0 WHERE id=?', (user_id,))
            now = datetime.now(ZoneInfo('America/Fortaleza')).replace(tzinfo=None).isoformat(timespec='minutes')
            db.execute('''UPDATE assignments SET status='absent',reason='Membro removido da equipe.'
              WHERE user_id=? AND event_id IN (SELECT id FROM events WHERE starts_at>=?)''', (user_id, now))
        return redirect('Membro removido e acesso bloqueado. Revise as participações futuras para substituir essa pessoa.', path='/membros')
    except ValueError as error:
        return redirect(str(error), True, '/membros')


@app.post('/roles/{role_id}/edit')
async def edit_role(role_id: int, request: Request):
    current_user(request, admin=True)
    form = await checked_form(request)
    try:
        name = required(form, 'name', 80)
        quantity = int(form.get('default_slots', 1))
        if not 1 <= quantity <= 10:
            raise ValueError('Use uma quantidade de 1 a 10 pessoas.')
        with database() as db:
            result = db.execute('UPDATE roles SET name=?,default_slots=? WHERE id=?', (name, quantity, role_id))
            if not result.rowcount:
                raise HTTPException(404, 'Função não encontrada.')
        return redirect('Função atualizada. A quantidade padrão será usada nas novas escalas.', path='/funcoes')
    except (ValueError, sqlite3.IntegrityError):
        return redirect('Informe um nome único e uma quantidade de 1 a 10 pessoas.', True, '/funcoes')


@app.get('/brand/logo')
def brand_logo():
    with database() as db:
        logo = db.execute("SELECT value FROM settings WHERE key='logo'").fetchone()
    if not logo:
        raise HTTPException(404)
    return Response(bytes(logo['value']), media_type='image/png', headers={'Cache-Control': 'no-cache', 'X-Content-Type-Options': 'nosniff'})


@app.get('/brand/theme.css')
def brand_theme():
    colors = branding()
    # Color values are also validated when read to keep this CSS endpoint inert.
    colors = {k: colors[k] if re.fullmatch(r'#[0-9a-fA-F]{6}', str(colors[k])) else v for k, v in DEFAULT_COLORS.items()}
    rgb = tuple(int(colors['primary_color'][i:i+2], 16) for i in (1, 3, 5))
    text = '#182018' if sum(c*w for c, w in zip(rgb, (.299, .587, .114))) > 150 else '#ffffff'
    sidebar_rgb = tuple(int(colors['sidebar_color'][i:i+2], 16) for i in (1, 3, 5))
    sidebar_text = '#182018' if sum(c*w for c, w in zip(sidebar_rgb, (.299, .587, .114))) > 150 else '#ffffff'
    css = ':root{' + ''.join(f'--{k.replace("_", "-")}:{v};' for k, v in colors.items()) + f'--green:{colors["primary_color"]};--button-text:{text};--sidebar-text:{sidebar_text};' + '}'
    return Response(css, media_type='text/css', headers={'Cache-Control': 'no-cache'})


@app.post('/settings/branding')
async def update_branding(request: Request):
    current_user(request, admin=True)
    form = await checked_form(request)
    try:
        colors = {}
        for key in DEFAULT_COLORS:
            color = str(form.get(key, ''))
            if not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
                raise ValueError('Selecione cores válidas para a marca.')
            colors[key] = color.lower()
        upload = form.get('logo')
        logo = None
        if upload and getattr(upload, 'filename', ''):
            raw = await upload.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError('A logo deve ter até 2 MB.')
            with Image.open(BytesIO(raw)) as image:
                if image.format not in ('PNG', 'JPEG', 'WEBP') or image.width * image.height > 4_000_000:
                    raise ValueError('Envie uma imagem PNG, JPG ou WebP de até 4 megapixels.')
                image.load()
                output = BytesIO()
                image.convert('RGBA').save(output, format='PNG')
                logo = output.getvalue()
        with database() as db:
            db.executemany('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', colors.items())
            if form.get('remove_logo'):
                db.execute("DELETE FROM settings WHERE key='logo'")
            if logo is not None:
                db.execute("INSERT INTO settings(key,value) VALUES('logo',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (logo,))
        return redirect('Identidade visual atualizada.', path='/configuracoes')
    except (ValueError, UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        message = str(error) if isinstance(error, ValueError) else 'Arquivo inválido. Envie uma imagem PNG, JPG ou WebP.'
        return redirect(message, True, '/configuracoes')
