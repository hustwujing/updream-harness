from fastapi.testclient import TestClient

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.services.api import app as api
from sandbox_harness.services.api.sessions import COOKIE, Sessions


def test_message_files_use_owner_item_and_original_position(tmp_path, monkeypatch):
    secret = "isolated-message-owner-secret"
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path/"files.db"),
                        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
                        session_signing_key=secret)
    app = api.create_app(settings)
    # Files must be visible before dispatch, including an unprocessed append.
    app.state.broker._schedule = lambda turn_id: None
    converted = []

    def convert(data, **options):
        converted.append((data, options["filename"]))
        return b"%PDF-fixture"

    monkeypatch.setattr(api, "presentation_pdf", convert)
    with TestClient(app) as client:
        sessions = Sessions(secret)
        client.cookies.set(COOKIE, sessions.resolve(None)[1])

        def upload(name, mime, data):
            return client.post('/api/uploads', params={'name':name, 'mime':mime}, content=data).json()

        def thread():
            return client.post('/api/threads', json={'harness':'codex', 'model':'gpt-5.6'}).json()['id']

        first, other = thread(), thread()
        uploads = [upload('图.png', 'image/png', b'first-image'),
                   upload('图.png', 'image/png', b'second-image'),
                   upload('slides.pptx', 'application/vnd.openxmlformats-officedocument.presentationml.presentation', b'slides')]
        created = client.post(f'/api/threads/{first}/turns', json={
            'message':'first', 'attachments':uploads, 'idempotency_key':'original-upload', 'delivery_mode':'queue'})
        assert created.status_code == 200
        turn = created.json()['id']
        appended = client.post(f'/api/turns/{turn}/inputs', json={
            'message':'again', 'attachments':[upload('图.png', 'image/png', b'new-image')],
            'idempotency_key':'appended-upload'})
        assert appended.is_success
        messages = client.get(f'/api/threads/{first}/items?latest=true&compact=true').json()
        first_item, next_item = [m for m in messages if m['type']=='user_message']
        assert [a['name'] for a in first_item['payload']['attachments']] == ['图.png','图 (2).png','slides.pptx']
        assert next_item['payload']['input_id'] == appended.json()['id']
        url = f"/api/threads/{first}/items/{first_item['id']}/attachments/"
        newer = f"/api/threads/{first}/items/{next_item['id']}/attachments/0"
        assert client.get(newer).content == b'new-image'
        assert client.get(url+'0').content == b'first-image'
        downloaded = client.get(url+'1')
        assert downloaded.content == b'second-image'
        assert downloaded.headers['content-disposition'].startswith('attachment;')
        response = client.get(url+'1?inline=true', headers={'Range':'bytes=0-2'})
        assert response.status_code == 206 and response.content == b'sec'
        assert response.headers['content-disposition'].startswith('inline;')
        assert client.get(url+'1', headers={'If-None-Match':response.headers['etag']}).status_code == 304
        assert client.get(url+'0?preview=true').status_code == 415
        assert client.get(url+'2?preview=true').content == b'%PDF-fixture'
        for invalid in [url+'-1', url+'3', url.replace(first, other)+'0']:
            assert client.get(invalid).status_code == 404
        client.cookies.set(COOKIE, sessions.resolve(None)[1])
        for foreign in [url+'1?inline=true', url+'2?preview=true', newer]:
            assert client.get(foreign).status_code == 404
        assert converted == [(b'slides','slides.pptx')]
