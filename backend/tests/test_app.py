import os
import re
import tempfile

os.environ['DATABASE_PATH'] = tempfile.mktemp(suffix='.db')
os.environ['SECRET_KEY'] = 'test-secret-key-only-for-tests-1234567890'
os.environ['ADMIN_PASSWORD'] = 'Admin-test-password-123'
os.environ['ADMIN_EMAIL'] = 'admin@example.com'

from fastapi.testclient import TestClient
from src.main import app, database
from src import main


def token(client):
    response = client.get('/')
    return re.search(r'name="csrf" value="([^"]+)"', response.text).group(1)


def post(client, url, **data):
    # Older flow tests deliberately request one position per selected function.
    if url == '/admin/events':
        for role_id in data.get('roles', []):
            data.setdefault(f'quantity_{role_id}', '1')
    return client.post(url, data={'csrf': token(client), **data})


def test_optional_email_and_username_login(tmp_path, monkeypatch):
    monkeypatch.setattr(main, 'DB', str(tmp_path / 'optional.db'))
    with TestClient(app) as admin, TestClient(app) as member:
        post(admin, '/login', email='admin@example.com', password='Admin-test-password-123')
        post(admin, '/admin/teams', name='Teste')
        for username in ('camera.teste', 'roteiro.teste'):
            response = post(admin, '/admin/members', name=username, username=username,
                            password='Member-password-123', team_id='1', roles=['1'])
            assert 'Cadastro realizado com sucesso' in response.text
        response = post(admin, '/admin/members', name='Duplicado', username='CAMERA.TESTE',
                        password='Member-password-123', team_id='1', roles=['1'])
        assert 'Registro duplicado' in response.text
        response = post(admin, '/admin/members', name='Sem login', password='Member-password-123', team_id='1', roles=['1'])
        assert 'Informe um nome de usuário' in response.text
        response = post(admin, '/admin/members', name='Inválido', email='invalido', username='valido',
                        password='Member-password-123', team_id='1', roles=['1'])
        assert 'e-mail válido' in response.text
        assert 'Visão geral' in post(member, '/login', email='CAMERA.TESTE', password='Member-password-123').text
        assert member.get('/equipes').status_code == 403
        assert 'camera.teste' in member.get('/conta').text
        with database() as db:
            assert db.execute('SELECT COUNT(*) FROM users WHERE email IS NULL').fetchone()[0] == 2


def test_existing_database_migration(tmp_path, monkeypatch):
    import sqlite3
    path = str(tmp_path / 'legacy.db')
    monkeypatch.setattr(main, 'DB', path)
    with sqlite3.connect(path) as db:
        db.executescript('''
          CREATE TABLE teams(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
          CREATE TABLE users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,is_admin INTEGER NOT NULL DEFAULT 0,team_id INTEGER REFERENCES teams(id));
          CREATE TABLE roles(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL);
          CREATE TABLE member_roles(user_id INTEGER REFERENCES users(id),role_id INTEGER REFERENCES roles(id),PRIMARY KEY(user_id,role_id));
          INSERT INTO teams VALUES(1,'Existente');
          INSERT INTO roles VALUES(1,'Câmera');
        ''')
        db.execute('INSERT INTO users VALUES(1,?,?,?,?,?)', ('Legado', 'legacy@example.com', main.password_hash('Legacy-password-123'), 0, 1))
        db.execute('INSERT INTO member_roles VALUES(1,1)')
    with TestClient(app) as client:
        assert 'Visão geral' in post(client, '/login', email='legacy@example.com', password='Legacy-password-123').text
        with database() as db:
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
            assert db.execute('SELECT role_id FROM member_roles WHERE user_id=1').fetchone()[0] == 1
            assert db.execute('SELECT username FROM users WHERE id=1').fetchone()[0] is None


def test_complete_schedule_and_authorization():
    with TestClient(app) as admin, TestClient(app) as member, TestClient(app) as other:
        assert admin.get('/').status_code == 200
        assert admin.post('/login', data={'email': 'admin@example.com', 'password': 'bad'}).status_code == 403
        assert 'inválidos' in post(admin, '/login', email='admin@example.com', password='bad').text
        assert post(admin, '/login', email='admin@example.com', password='Admin-test-password-123').status_code == 200
        post(admin, '/admin/teams', name='Domingo')
        post(admin, '/admin/members', name='Ana', email='ana@example.com', password='Member-password-123', team_id='1', roles=['1'])
        post(admin, '/admin/members', name='Bia', email='bia@example.com', password='Member-password-123', team_id='1', roles=['2'])
        response = post(admin, '/admin/events', title='Encontro', starts_at='2027-01-10T18:00', team_id='1', roles=['1', '2'])
        assert 'Escala gerada!' in response.text
        post(member, '/login', email='ana@example.com', password='Member-password-123')
        post(other, '/login', email='bia@example.com', password='Member-password-123')
        assert post(member, '/admin/teams', name='Proibido').status_code == 403
        with database() as db:
            aid = db.execute('SELECT id FROM assignments WHERE user_id=(SELECT id FROM users WHERE email=?)', ('ana@example.com',)).fetchone()['id']
        assert post(other, f'/assignments/{aid}/respond', status='confirmed').status_code == 403
        assert 'Sua resposta foi registrada' in post(member, f'/assignments/{aid}/respond', status='confirmed').text
        assert 'justificativa' in post(member, f'/assignments/{aid}/respond', status='absent').text
        post(member, '/unavailable', day='2027-01-10', reason='Viagem em família')
        with database() as db:
            assignment = db.execute('SELECT * FROM assignments WHERE id=?', (aid,)).fetchone()
            assert assignment['status'] == 'absent'
            assert assignment['reason'] == 'Viagem em família'
        response = post(admin, '/admin/events', title='Sem disponíveis', starts_at='2027-01-10T20:00', team_id='1', roles=['1'])
        assert 'Não há membros disponíveis' in response.text
        with database() as db:
            assert db.execute('SELECT COUNT(*) FROM events').fetchone()[0] == 1
        assert 'Senha atualizada' in post(member, '/password', current_password='Member-password-123', password='Changed-password-456').text
        post(member, '/logout')
        assert 'Bom ter você aqui' in member.get('/').text
        assert 'Visão geral' in post(member, '/login', email='ana@example.com', password='Changed-password-456').text
        # Each area has its own page; unrelated forms must not leak into it.
        sections = {
            '/equipes': '/admin/teams', '/membros': '/admin/members',
            '/funcoes': '/admin/roles', '/escalas/nova': '/admin/events',
            '/disponibilidade': '/unavailable', '/conta': '/password',
        }
        for path, action in sections.items():
            response = admin.get(path)
            assert response.status_code == 200
            assert f'action="{action}"' in response.text
            for other_action in sections.values():
                if other_action != action:
                    assert f'action="{other_action}"' not in response.text
            if path != '/escalas/nova':
                assert f'href="{path}" class="active" aria-current="page"' in response.text
        for path in ('/equipes', '/membros', '/funcoes', '/escalas/nova'):
            assert member.get(path).status_code == 403
        for path in ('/', '/escalas', '/disponibilidade', '/conta'):
            assert member.get(path).status_code == 200
        assert 'action="/admin/events"' not in admin.get('/').text
        assert 'action="/admin/events"' not in admin.get('/escalas').text
        assert 'class="status absent"' in admin.get('/escalas').text
        response = admin.post('/admin/teams', data={'csrf': token(admin), 'name': 'Equipe nova'}, follow_redirects=False)
        assert response.headers['location'].startswith('/equipes?')
        post(member, '/logout')
        assert 'Bom ter você aqui' in member.get('/escalas').text
