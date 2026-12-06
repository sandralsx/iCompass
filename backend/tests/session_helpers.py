def prepare(client, account=False):
    session = client.get('/api/v1/auth/session').json()
    client.headers['X-CSRF-Token'] = session['csrf_token']
    if account and not session['authenticated']:
        response = client.post(
            '/api/v1/auth/register',
            json={'email': 'fixture@example.test', 'password': 'FixturePassword123'},
        )
        assert response.status_code == 200, response.text
        session = response.json()
        client.headers['X-CSRF-Token'] = session['csrf_token']
    return session
