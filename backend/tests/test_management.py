from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from tests.test_app import post, token
from src import main


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(main, 'DB', str(tmp_path / 'management.db'))


def login_admin(client):
    post(client, '/login', email='admin@example.com', password='Admin-test-password-123')


def create_user(client, username, profile='member', team_id=1, roles=('1',)):
    response = post(client, '/admin/members', name=username, username=username,
                    profile=profile, team_id=str(team_id) if team_id else '',
                    roles=list(roles), password='Member-password-123')
    assert 'Cadastro realizado com sucesso' in response.text
    with main.database() as db:
        return db.execute('SELECT id FROM users WHERE username=?', (username,)).fetchone()[0]


def test_access_profiles_and_last_admin(isolated):
    with TestClient(main.app) as admin, TestClient(main.app) as leader, TestClient(main.app) as member, TestClient(main.app) as second:
        login_admin(admin)
        post(admin, '/admin/teams', name='Equipe A')
        leader_id = create_user(admin, 'lider', 'leader', roles=())
        member_id = create_user(admin, 'membro')
        response = post(admin, '/admin/users/1/access', profile='member', team_id='1')
        assert 'último administrador' in response.text
        with main.database() as db:
            assert db.execute('SELECT is_admin FROM users WHERE id=1').fetchone()[0] == 1
        second_id = create_user(admin, 'admin.extra', 'admin', team_id=None, roles=())
        post(second, '/login', email='admin.extra', password='Member-password-123')
        assert second.get('/configuracoes').status_code == 200
        post(leader, '/login', email='lider', password='Member-password-123')
        post(member, '/login', email='membro', password='Member-password-123')
        assert leader.get('/escalas/nova').status_code == 200
        for client in (leader, member):
            for path in ('/equipes', '/funcoes', '/configuracoes'):
                assert client.get(path).status_code == 403
            assert post(client, f'/admin/users/{member_id}/access', profile='admin').status_code == 403
            assert post(client, '/admin/members', username='intruso', profile='admin').status_code == 403
            assert post(client, '/settings/branding', **main.DEFAULT_COLORS).status_code == 403
        assert leader.get('/membros').status_code == 200
        assert member.get('/membros').status_code == 403
        post(admin, f'/admin/users/{member_id}/access', profile='leader', team_id='1')
        assert member.get('/escalas/nova').status_code == 200
        post(second, f'/admin/users/{leader_id}/access', profile='member', team_id='1')
        assert leader.get('/escalas/nova').status_code == 403
        with main.database() as db:
            assert db.execute('SELECT is_admin FROM users WHERE id=?', (second_id,)).fetchone()[0] == 1
        response = post(second, f'/admin/users/{second_id}/access', profile='leader', team_id='1')
        assert response.status_code == 200
        assert 'Perfil de acesso atualizado' in response.text
        assert second.get('/configuracoes').status_code == 403


def test_leader_schedule_scope_and_edits(isolated):
    with TestClient(main.app) as admin, TestClient(main.app) as leader, TestClient(main.app) as member:
        login_admin(admin)
        post(admin, '/admin/teams', name='Equipe A')
        post(admin, '/admin/teams', name='Equipe B')
        create_user(admin, 'lider', 'leader', roles=())
        first = create_user(admin, 'camera.um', roles=('1', '2'))
        second = create_user(admin, 'camera.dois', roles=('1', '2'))
        outsider = create_user(admin, 'outra.equipe', team_id=2)
        post(leader, '/login', email='lider', password='Member-password-123')
        post(member, '/login', email='camera.um', password='Member-password-123')
        assert 'Escala gerada!' in post(leader, '/admin/events', title='Evento A', starts_at='2027-02-01T18:00', team_id='1', roles=['1', '2']).text
        post(admin, '/admin/events', title='Evento B', starts_at='2027-02-01T18:00', team_id='2', roles=['1'])
        assert 'Evento B' not in leader.get('/escalas').text
        assert leader.get('/escalas/1/editar').status_code == 200
        assert 'selected' in leader.get('/escalas/1/editar').text
        assert leader.get('/escalas/2/editar').status_code == 403
        assert member.get('/escalas/1/editar').status_code == 403
        assert post(leader, '/admin/events', title='Proibido', starts_at='2027-02-05T18:00', team_id='2', roles=['1']).status_code == 403
        assert post(leader, '/escalas/2/editar', title='Proibido', starts_at='2027-02-01T18:00', member_1=outsider).status_code == 403
        assert post(member, '/escalas/1/editar', title='Proibido', starts_at='2027-02-01T18:00', member_1=first).status_code == 403
        with main.database() as db:
            db.execute("UPDATE assignments SET status='confirmed' WHERE event_id=1")
            original = db.execute('SELECT * FROM assignments WHERE event_id=1').fetchall()
        fields = {f'member_{a["role_id"]}': str(a['user_id']) for a in original}
        assert 'Escala atualizada' in post(leader, '/escalas/1/editar', title='Novo título', starts_at='2027-02-01T18:00', **fields).text
        with main.database() as db:
            assert db.execute("SELECT COUNT(*) FROM assignments WHERE event_id=1 AND status='confirmed'").fetchone()[0] == 2
        assert 'pessoa diferente' in post(leader, '/escalas/1/editar', title='Inválido', starts_at='2027-02-01T18:00', member_1=first, member_2=first).text
        assert 'habilitados' in post(leader, '/escalas/1/editar', title='Inválido', starts_at='2027-02-01T18:00', member_1=outsider).text
        swapped = {'member_1': fields['member_2'], 'member_2': fields['member_1']}
        assert 'Escala atualizada' in post(leader, '/escalas/1/editar', title='Troca', starts_at='2027-02-01T18:00', **swapped).text
        with main.database() as db:
            assert db.execute("SELECT COUNT(*) FROM assignments WHERE event_id=1 AND status='pending'").fetchone()[0] == 2
            for a in original:
                assert not db.execute('SELECT 1 FROM assignments WHERE id=?', (a['id'],)).fetchone()
            db.execute("UPDATE assignments SET status='confirmed' WHERE event_id=1")
        post(member, '/unavailable', day='2027-02-02', reason='Viagem')
        assert 'indisponível' in post(leader, '/escalas/1/editar', title='Inválido', starts_at='2027-02-02T18:00', **swapped).text
        with main.database() as db:
            assert db.execute('SELECT starts_at FROM events WHERE id=1').fetchone()[0] == '2027-02-01T18:00'
        post(leader, '/escalas/1/editar', title='Nova data', starts_at='2027-02-03T18:00', **swapped)
        with main.database() as db:
            assert db.execute("SELECT COUNT(*) FROM assignments WHERE event_id=1 AND status='pending'").fetchone()[0] == 2
        # Another event on the selected date blocks the edit and rolls back all changes.
        post(admin, '/admin/events', title='Conflito', starts_at='2027-02-04T18:00', team_id='1', roles=['1', '2'])
        assert 'outra transmissão' in post(leader, '/escalas/1/editar', title='Inválido', starts_at='2027-02-04T18:00', **swapped).text


def test_branding_upload_validation_and_persistence(isolated):
    colors = {'primary_color': '#123abc', 'sidebar_color': '#ffffff', 'background_color': '#eeeedd'}
    with TestClient(main.app) as admin:
        login_admin(admin)
        assert admin.get('/brand/logo').status_code == 404
        assert admin.post('/settings/branding', data=colors).status_code == 403
        image = BytesIO()
        Image.new('RGBA', (20, 20), (25, 50, 75, 255)).save(image, format='PNG')
        response = admin.post('/settings/branding', data={'csrf': token(admin), **colors}, files={'logo': ('logo.png', image.getvalue(), 'image/png')})
        assert 'Identidade visual atualizada' in response.text
        logo = admin.get('/brand/logo')
        assert logo.status_code == 200 and logo.headers['content-type'] == 'image/png'
        assert Image.open(BytesIO(logo.content)).size == (20, 20)
        css = admin.get('/brand/theme.css').text
        assert '--primary-color:#123abc' in css
        assert '--sidebar-text:#182018' in css
        assert 'brand-logo' in admin.get('/').text
        invalid = admin.post('/settings/branding', data={'csrf': token(admin), **colors}, files={'logo': ('fake.png', b'<script>bad</script>', 'image/png')})
        assert 'Arquivo inválido' in invalid.text
        invalid = admin.post('/settings/branding', data={'csrf': token(admin), **colors}, files={'logo': ('large.png', b'x' * (2 * 1024 * 1024 + 1), 'image/png')})
        assert 'até 2 MB' in invalid.text
        assert 'cores válidas' in post(admin, '/settings/branding', **{**colors, 'primary_color': 'red;bad'}).text
        assert admin.get('/brand/logo').content == logo.content
    with TestClient(main.app) as admin:
        assert '--primary-color:#123abc' in admin.get('/brand/theme.css').text
        assert 'brand-logo' in admin.get('/').text
        login_admin(admin)
        post(admin, '/settings/branding', **colors, remove_logo='1')
        assert admin.get('/brand/logo').status_code == 404
