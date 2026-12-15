import sqlite3

from fastapi.testclient import TestClient

from src import main
from tests.test_app import post, token
from tests.test_management import isolated, login_admin, create_user


def test_three_camera_and_three_script_positions(isolated):
    with TestClient(main.app) as admin:
        login_admin(admin)
        post(admin, '/admin/teams', name='Transmissão')
        for index in range(3):
            create_user(admin, f'camera.{index}', roles=('1', '2'))
            create_user(admin, f'roteiro.{index}', roles=('2',))
        create_user(admin, 'graficos', roles=('3',))
        create_user(admin, 'corte', roles=('4',))
        response = post(admin, '/admin/events', title='Oito pessoas', starts_at='2027-05-01T18:00', team_id='1',
                        roles=['1', '2', '3', '4'], quantity_1='3', quantity_2='3')
        assert 'Escala gerada!' in response.text
        with main.database() as db:
            counts = dict(db.execute('SELECT role_id,COUNT(*) FROM assignments WHERE event_id=1 GROUP BY role_id').fetchall())
            assert counts == {1: 3, 2: 3, 3: 1, 4: 1}
            assert db.execute('SELECT COUNT(DISTINCT user_id) FROM assignments WHERE event_id=1').fetchone()[0] == 8
            original = db.execute('SELECT * FROM assignments WHERE event_id=1 ORDER BY role_id,slot').fetchall()
            db.execute("UPDATE assignments SET status='confirmed' WHERE event_id=1")
        assert 'Câmera 3' in admin.get('/escalas').text
        assert 'Roteiro 3' in admin.get('/escalas/1/editar').text
        fields = {}
        for row in original:
            fields.setdefault(f'member_{row["role_id"]}', []).append(str(row['user_id']))
        fields['member_1'].reverse()
        assert 'Escala atualizada' in post(admin, '/escalas/1/editar', title='Reorganizada', starts_at='2027-05-01T18:00', **fields).text
        with main.database() as db:
            assert db.execute("SELECT COUNT(*) FROM assignments WHERE status='confirmed'").fetchone()[0] == 8
        fields['member_1'][0] = fields['member_1'][1]
        assert 'pessoa diferente' in post(admin, '/escalas/1/editar', title='Inválida', starts_at='2027-05-01T18:00', **fields).text
        # Defaults on the real API are three positions even when quantities are omitted.
        response = admin.post('/admin/events', data={'csrf': token(admin), 'title': 'Padrão', 'starts_at': '2027-05-02T18:00', 'team_id': '1', 'roles': ['1', '2']})
        assert 'Escala gerada!' in response.text
        response = post(admin, '/admin/events', title='Sem gente suficiente', starts_at='2027-05-03T18:00', team_id='1', roles=['1'], quantity_1='4')
        assert 'Não há membros disponíveis' in response.text
        with main.database() as db:
            assert db.execute('SELECT COUNT(*) FROM events').fetchone()[0] == 2


def test_leader_manages_only_own_standard_members(isolated):
    with TestClient(main.app) as admin, TestClient(main.app) as leader, TestClient(main.app) as member:
        login_admin(admin)
        post(admin, '/admin/teams', name='Minha equipe')
        post(admin, '/admin/teams', name='Outra equipe')
        leader_id = create_user(admin, 'lider', 'leader', roles=())
        outsider = create_user(admin, 'fora.equipe', team_id=2)
        second_leader = create_user(admin, 'lider.dois', 'leader', roles=())
        post(leader, '/login', email='lider', password='Member-password-123')
        response = post(leader, '/admin/members', name='Pessoa nova', username='pessoa.nova', profile='member', team_id='1', roles=['1'], password='Member-password-123')
        assert 'Cadastro realizado' in response.text
        with main.database() as db:
            target = db.execute("SELECT id FROM users WHERE username='pessoa.nova'").fetchone()[0]
        assert 'fora.equipe' not in leader.get('/membros').text
        for profile, team in (('admin', '1'), ('leader', '1'), ('member', '2')):
            assert post(leader, '/admin/members', name='Proibido', username='proibido', profile=profile, team_id=team, roles=['1'], password='Member-password-123').status_code == 403
        for uid in (1, outsider, second_leader, leader_id):
            assert post(leader, f'/members/{uid}/roles', roles=['2']).status_code == 403
            assert post(leader, f'/members/{uid}/remove').status_code == 403
        assert post(leader, '/roles/1/edit', name='Não permitido', default_slots='1').status_code == 403
        assert 'Funções do membro atualizadas' in post(leader, f'/members/{target}/roles', roles=['1', '2']).text
        post(member, '/login', email='pessoa.nova', password='Member-password-123')
        assert post(member, f'/members/{target}/roles', roles=['3']).status_code == 403
        assert post(member, f'/members/{outsider}/remove').status_code == 403
        assert leader.post(f'/members/{target}/remove').status_code == 403
        post(leader, '/admin/events', title='Histórico', starts_at='2020-01-01T18:00', team_id='1', roles=['1'])
        post(leader, '/admin/events', title='Futura', starts_at='2099-01-01T18:00', team_id='1', roles=['1'])
        assert 'Membro removido' in post(leader, f'/members/{target}/remove').text
        assert 'Bom ter você aqui' in member.get('/').text
        assert 'inválidos' in post(TestClient(main.app), '/login', email='pessoa.nova', password='Member-password-123').text
        with main.database() as db:
            assert db.execute('SELECT active FROM users WHERE id=?', (target,)).fetchone()[0] == 0
            assert db.execute("SELECT status FROM assignments WHERE user_id=? AND event_id=(SELECT id FROM events WHERE title='Futura')", (target,)).fetchone()[0] == 'absent'
            assert db.execute("SELECT status FROM assignments WHERE user_id=? AND event_id=(SELECT id FROM events WHERE title='Histórico')", (target,)).fetchone()[0] == 'pending'
        assert 'Não há membros disponíveis' in post(leader, '/admin/events', title='Sem membro', starts_at='2099-01-02T18:00', team_id='1', roles=['2']).text
        assert 'próprio acesso' in post(admin, '/members/1/remove').text


def test_role_edit_preserves_links_and_survives_restart(isolated):
    with TestClient(main.app) as admin:
        login_admin(admin)
        post(admin, '/admin/teams', name='Equipe')
        uid = create_user(admin, 'camera')
        post(admin, '/admin/events', title='Legado', starts_at='2027-06-01T18:00', team_id='1', roles=['1'])
        assert 'Função atualizada' in post(admin, '/roles/1/edit', name='Câmera principal', default_slots='3').text
        assert 'Câmera principal' in admin.get('/escalas').text
        assert 'nome único' in post(admin, '/roles/1/edit', name='Roteiro', default_slots='3').text
        with main.database() as db:
            assert db.execute('SELECT role_id FROM member_roles WHERE user_id=?', (uid,)).fetchone()[0] == 1
    with TestClient(main.app):
        with main.database() as db:
            assert db.execute("SELECT COUNT(*) FROM roles WHERE name='Câmera'").fetchone()[0] == 0
            assert db.execute('SELECT COUNT(*) FROM assignments').fetchone()[0] == 1


def test_populated_assignment_migration(tmp_path, monkeypatch):
    path = str(tmp_path / 'legacy_slots.db')
    monkeypatch.setattr(main, 'DB', path)
    with sqlite3.connect(path) as db:
        db.executescript('''
          CREATE TABLE teams(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL);
          CREATE TABLE roles(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL);
          CREATE TABLE users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE,username TEXT UNIQUE,password TEXT NOT NULL,is_admin INTEGER DEFAULT 0,team_id INTEGER REFERENCES teams(id));
          CREATE TABLE events(id INTEGER PRIMARY KEY,title TEXT NOT NULL,starts_at TEXT NOT NULL,team_id INTEGER REFERENCES teams(id));
          CREATE TABLE assignments(id INTEGER PRIMARY KEY,event_id INTEGER REFERENCES events(id),user_id INTEGER REFERENCES users(id),role_id INTEGER REFERENCES roles(id),status TEXT DEFAULT 'pending',reason TEXT DEFAULT '',UNIQUE(event_id,user_id),UNIQUE(event_id,role_id));
          INSERT INTO teams VALUES(1,'Equipe');
          INSERT INTO roles VALUES(1,'Câmera');
          INSERT INTO users VALUES(1,'Legado','legacy@example.com',NULL,'unused',1,1);
          INSERT INTO events VALUES(1,'Anterior','2027-01-01T18:00',1);
          INSERT INTO assignments VALUES(7,1,1,1,'confirmed','Preservar');
        ''')
    with TestClient(main.app):
        with main.database() as db:
            row = db.execute('SELECT * FROM assignments WHERE id=7').fetchone()
            assert row['slot'] == 1 and row['status'] == 'confirmed' and row['reason'] == 'Preservar'
            assert db.execute('SELECT default_slots FROM roles WHERE id=1').fetchone()[0] == 3
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
